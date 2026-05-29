import ast
import glob
import os
import re
import shutil
import sys
import time
import traceback
from datetime import datetime, timezone
from typing import List

from crewai import Agent, Crew, Process, Task, LLM
from crewai.tasks.output_format import OutputFormat
from crewai.project import CrewBase, agent, crew, task
from crewai.tools import tool

import litellm
import numpy as np
from termcolor import colored

#from crewai_tools import DallETool

from dotenv import load_dotenv
load_dotenv()

CACHE_DIR=""

#from langchain_groq import ChatGroq
#from buzz_weekly_crew.tools.social_tools import SocialTools
from buzz_weekly_crew.tools.browser_tools import BrowserTools
from buzz_weekly_crew.tools.browser_tools import extraire_nom_site
from buzz_weekly_crew.tools.gmail_tools import GmailTools

import buzz_weekly_crew.tools.tools_markdown as MarkdownTools

from buzz_weekly_crew.tools import tools_litellm
from buzz_weekly_crew.tools import tools_classifier
from buzz_weekly_crew.tools import common_tools
from buzz_weekly_crew.models import Report
from buzz_weekly_crew.models import ArticlesFeeds
from buzz_weekly_crew.models import ArticleFeed
from buzz_weekly_crew.models import FusionMetadata
from buzz_weekly_crew.enum import RelevanceClass
from pydantic import ValidationError

from tools.unified_logging import log_emoji

from bs4 import BeautifulSoup
import hashlib


def _coerce_articles_feeds(value) -> ArticlesFeeds:
	"""Convertit dict / list / str / ArticlesFeeds en ArticlesFeeds.
	CrewAI peut passer n'importe lequel de ces types à un @tool.
	"""
	if isinstance(value, ArticlesFeeds):
		return value
	if isinstance(value, list):
		return ArticlesFeeds(title="", description="", sources=value)
	if isinstance(value, dict):
		if "sources" not in value:
			value = {"title": "", "description": "", "sources": []}
		return ArticlesFeeds.model_validate(value)
	if isinstance(value, str):
		try:
			data = json.loads(value)
		except json.JSONDecodeError:
			data = ast.literal_eval(value)
		if isinstance(data, list):
			data = {"title": "", "description": "", "sources": data}
		return ArticlesFeeds.model_validate(data)
	raise TypeError(f"Impossible de convertir {type(value)} en ArticlesFeeds")

from tqdm import tqdm
from urllib.parse import urlparse

import json

from selenium import webdriver
from selenium.webdriver.chrome.service import Service as ChromeService
from webdriver_manager.chrome import ChromeDriverManager
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

from pathlib import Path

from collections import defaultdict

# Import des outils de debug
from tools.tools_summarize import clean_article_data_for_crew_loading

# Use a constant for the LLM configuration
#LLM = ChatGroq(
#	model=f"groq/{os.getenv('GROQ_MODEL_NAME', 'llama3-70b-8192')}",
#	temperature=1.5, 
#	groq_api_key=os.getenv('GROQ_API_KEY')
#)
#USE_OPENAI = os.getenv('USE_OPENAI', False)

# Use a constant for the DALL-E tool configuration
# DALLE_TOOL = DallETool(model="dall-e-3", size="1792x1024", quality="hd", n=1)

def parse_path_load_json(path: str, cache_classifier_dir:str, delta_days: int, filter_out:dict, existing_hashes:dict, HASH_DB_FILE:str, articles_by_feed:int, interactive_mode: bool=False) -> dict:

	articles = []

	MAX_PER_SOURCE =articles_by_feed
	# Compteur par source
	source_counter = defaultdict(int)

	if not os.path.exists(path):
		print(f"❌ Le dossier '{path}' n'existe pas.")
		return articles

	filter_out_site = filter_out.get("filter_out_sites", [])

	all_files=os.listdir(path)

	counter_loop=1
	for file_name in all_files:
		file_path = os.path.join(path, file_name)
		#print(f" {counter_loop}/{len(all_files)} - {file_path} ") 

		if file_name.endswith(".json") and os.path.isfile(file_path):
			try:
				with open(file_path, "r", encoding="utf-8") as f:
					data = json.load(f)

				# Nettoyer les données pour alléger le contexte LLM
				# Nettoyage optimisé pour CrewAI : purge les champs raw pour économiser les tokens
				data = clean_article_data_for_crew_loading(data, purge_raw_fields=True)

				# Validation avec Pydantic
				try:
					article = ArticleFeed.model_validate(data)
				except ValidationError as e:
					print("⚠️ Erreur de validation :")
					continue

				# Si l'écart de date entre la date de publication et la date courante est <= delta_days, on l'ajoute à la liste
				if((BrowserTools.date_diff_exceeds_rss(article.publish_date, delta_days))):

					if common_tools.should_exclude_url(article.link, filter_out_site):
						print(f"❌ URL à exclure (domaine dans le filtre de config) : {article.link}")
					else:

						# 1. Extraire les hash existants dans un set pour rapidité
						hash_ids = {entry["id"] for entry in existing_hashes}

						# 2. Comparer avec article.hash						
						if article.hash in hash_ids:
							print(f"[❌\u00A0] URL à exclure (déjà envoyé) : {article.hash} présent dans {HASH_DB_FILE}")
						else:

							date_input = article.publish_date.strip()
							if date_input=="":
								print (f" [❌\u00A0] La chaîne de date est vide → remplacement par la date du jour.")

								# vous créez un datetime aware en UTC
								now_utc = datetime.now(timezone.utc)

								# isoformat() inclut le décalage "+00:00"
								article.publish_date = now_utc.isoformat()
								# --> '2025-05-20T14:30:15.123456+00:00'						

							if source_counter[article.source_name] < MAX_PER_SOURCE:

								classifer_status =True
								if (interactive_mode):
									classifer_status = tools_classifier.add_data( cache_classifier_dir=cache_classifier_dir, article=article) 
								else:
									classifer_status= tools_classifier.predict_class(
																		query=article.source_query.strip(), 
																		title= article.title, 
																		description=article.description, 
																		model_dir=cache_classifier_dir)

								if(classifer_status!= RelevanceClass.PERTINENT and classifer_status!= RelevanceClass.INCONNU ):
									print(colored(f"[❌\u00A0] URL exclue car non pertinente selon le classifier","red"))
								else :
									articles.append(article)
									source_counter[article.source_name] += 1
									print(f"\t[➕\u00A0] Append article {article.title} from {file_name} for source '{article.source_name}' to the list")
							else:
								print(f"❌ Limite atteinte pour la source {article.source_name} / query : {article.source_query} - Max {MAX_PER_SOURCE} articles")
				else: 
					#print(f"[⌛❌\u00A0] Publish_date too far: {article.publish_date} - Delta_days: {delta_days} ")
					nop=1

			except Exception as e:
				print(f"⚠️ Erreur dans le fichier {file_name} : {e}")
			

			#except (json.JSONDecodeError, ValidationError) as e:
			#	print(f"⚠️ Erreur dans le fichier {file_name} : {e}")
			#	continue

		counter_loop=counter_loop+1
	return articles

def load_cache_articles(path_feed_contents: str, path_news_contents: str, path_mastodon_contents: str , cache_classifier_dir: str , articles_by_feed:int, number_of_articles_from_news_feed:int, delta_days: int, blog_code: str, cache_hash_sent_dir :str, interactive_mode : bool) -> List[ArticleFeed]:

	HASH_DB_FILE = os.path.join(cache_hash_sent_dir, "sent_article_hashes.json")
	existing_hashes = common_tools.load_hash_db(HASH_DB_FILE)

	CONFIG_FILTER_OUT_PATH_FILE=Path(os.getenv('CONFIG_FILTER_OUT_PATH_FILE', '') )
	with CONFIG_FILTER_OUT_PATH_FILE.open("r", encoding="utf-8") as f:
		filter_out = json.load(f)

	filter_out_sites = filter_out.get("sites", [])

	# Renvoie le premier dict dont blog_code vaut "SILFR", ou None si inexistant
	filter_out_site = next(
	    (s for s in filter_out_sites if s.get("blog_code") == blog_code),
	    None
	)

	# Chargement des articles issus d'une recherche Bing News
	articles_news= parse_path_load_json(path_news_contents, cache_classifier_dir, delta_days, filter_out_site, existing_hashes, HASH_DB_FILE, number_of_articles_from_news_feed, interactive_mode)

	# Chargement des articles issus des flux RSS
	articles_feed= parse_path_load_json(path_feed_contents, cache_classifier_dir, delta_days, filter_out_site, existing_hashes, HASH_DB_FILE, articles_by_feed, interactive_mode)

	# Chargement des articles issus des flux RSS
	articles_mastodon= parse_path_load_json(path_mastodon_contents, cache_classifier_dir, delta_days, filter_out_site, existing_hashes, HASH_DB_FILE, articles_by_feed, interactive_mode)

	# Concaténation des deux listes d'articles
	articles = articles_news + articles_feed + articles_mastodon

	print(f"[📥\u00A0] {len(articles_news)} articles chargés depuis {path_news_contents}")
	print(f"[📥\u00A0] {len(articles_feed)} articles chargés depuis {path_feed_contents}")
	print(f"[📥\u00A0] {len(articles_mastodon)} articles chargés depuis {path_mastodon_contents}")

	print(f"[📥\u00A0] {len(articles)} articles chargés au total")
	print(f"[📥\u00A0] {len(existing_hashes)} articles déjà envoyés")

	return articles

def _inject_toc_tool(cache_generated_dir: str) -> str:
	raw_path = os.path.join(cache_generated_dir, "6_final_result.md")
	final_path = os.path.join(cache_generated_dir, "6_final_result_with_toc.md")

	try:
		shutil.copyfile(raw_path, raw_path.replace(".md", "_raw.md"))  # sauvegarde
		MarkdownTools.inject_toc_from_file(raw_path, final_path)

		# Lecture du contenu enrichi
		with open(final_path, "r", encoding="utf-8") as f:
			content = f.read()

		return content  # ✅ retourne le contenu markdown enrichi			

	except Exception as e:
		return f"❌ Erreur TOC : {e}"

def _save_sent_hash_tool(cache_hash_sent_dir: str, articles_feed: ArticlesFeeds) -> str:
	HASH_DB_FILE = os.path.join(cache_hash_sent_dir, "sent_article_hashes.json")
	existing_hashes = common_tools.load_hash_db(HASH_DB_FILE)  # list of {"id": ..., "date": ...}

	# Convertir articles_feed en dict si besoin
	if hasattr(articles_feed, "dict") and callable(articles_feed.dict):
		articles_feed = articles_feed.dict()
	elif hasattr(articles_feed, "to_dict") and callable(articles_feed.to_dict):
		articles_feed = articles_feed.to_dict()
	else:
		raise TypeError(f"Impossible de convertir {type(articles_feed).__name__!r} en dict")

	# Index rapide des ID déjà vus
	existing_ids = {h["id"] for h in existing_hashes if "id" in h}

	# Date actuelle au format "YYYY-MM-DD HH:MM"
	now = datetime.now()
	timestamp_str = now.strftime('%Y-%m-%d %H:%M')

	# Liste pour nouveaux éléments
	new_hashes = []

	for article in articles_feed.get("sources", []):
		hash_key = article.get("hash")
		if hash_key and hash_key not in existing_ids:
			print(f"✅ Nouveau hash ajouté : {hash_key}")
			new_hashes.append({"id": hash_key, "date": timestamp_str})
			existing_ids.add(hash_key)

	# Fusion
	all_hashes = existing_hashes + new_hashes

	# ✅ Purge : supprimer les entrées de plus de 30 jours
	def is_recent(entry):
		try:
			entry_date = datetime.strptime(entry["date"], "%Y-%m-%d %H:%M")
			return (now - entry_date).days <= 30
		except Exception:
			return False  # si la date est invalide, on jette

	filtered_hashes = [h for h in all_hashes if is_recent(h)]

	# ✅ Tri par date décroissante
	sorted_hashes = sorted(filtered_hashes, key=lambda h: h["date"], reverse=True)

	# Sauvegarde
	common_tools.save_hash_db(HASH_DB_FILE, sorted_hashes)

	ret = f"✅ {len(sorted_hashes)} hash enregistrés (après purge)"
	#print(ret)
	return ret


@CrewBase
class BuzzWeeklyCrew():
	"""LlmCrew crew"""

	def report_to_markdown(data: dict) -> str:
		report = Report.model_validate(data)
		markdow=report.to_markdown()
		return markdow

# Définir le répertoire de cache , setté dans le constructeur de la classe
#CACHE_DIR = ""

# Définir le répertoire de résultats, setté dans le constructeur de la classe
#GENERATED_DIR = ""

	def __init__(self, MODEL, API_BASE, SITE):
		# Même avec Ollama il faut passer un API_KEY vide
		self.CACHE_DIR =  SITE['cache_dir']
		CACHE_DIR = self.CACHE_DIR
		os.makedirs(self.CACHE_DIR, exist_ok=True)

		self.GENERATED_DIR = SITE['cache_generated_dir']
		os.makedirs(self.GENERATED_DIR, exist_ok=True)

		self.site= SITE
		self.my_llm = LLM(
						model=MODEL, 
						base_url=API_BASE, 
						api_key=os.getenv('OPENAI_API_KEY','')
						)

	agents_config = 'config/agents.yaml'
	tasks_config = 'config/tasks.yaml'

	def _create_agent(self, config_key, tools):
		"""Helper method to create agents with common configuration"""
		return Agent(
			config=self.agents_config[config_key],
			tools=tools,
			allow_delegation=False,
			verbose=True,
			llm=self.my_llm,
		)

	def _create_task(self, config_key, agent, output_file, context):
		"""Helper method to create tasks with common configuration"""
		return Task(
			config=self.tasks_config[config_key],
			agent=agent,
			output_file=output_file,
			context=context
		)

# -----------------------------------
# Generic agent for technical tools with no LLM involvement
# -----------------------------------
	@agent
	def silent_agent(self) -> Agent:
		return Agent(
			role="Opérateur d'outil",
			goal="Appeler un outil technique sans transformation",
			backstory="Tu es un agent technique silencieux. Tu n’interviens pas sur le contenu, tu déclenches juste un traitement ou une action précise quand on te le demande.",
			verbose=True,
		)

# -----------------------------------
# Researcher agent and get content and summarize and task
# -----------------------------------
	@agent
	def news_researcher_all_in_one(self) -> Agent:

		llm_config = LLM(
			model="openai/gpt-4.1-mini",
			max_completion_tokens=32000,
			api_key=os.getenv("OPENAI_API_KEY", ""),
		)

		agent_config = self.agents_config["news_researcher"]

		# Récupérer l'objet outil
		tool = self.get_articles_from_feeds_and_summarize
		# Configurer l'attribut result_as_answer directement sur l'objet
		tool.result_as_answer = True		

		agent = Agent(
					role=agent_config["role"],
					goal=agent_config["goal"],
					backstory=agent_config["backstory"],
					llm=llm_config,
					use_local_llm=True,     # 👈 Si jamais tu veux le forcer explicitement
					verbose=True,
					tools=[tool],		
					output_json=ArticlesFeeds,
		)

		return agent

	@task
	def extract_rss_task_all_in_one(self) -> Task:
		return Task(
			config=self.tasks_config['extract_rss_task'],
			agent=self.news_researcher_all_in_one(), 			
			output_pydantic=ArticlesFeeds,
			#output_format=OutputFormat.RAW,			
			output_file=f'{self.GENERATED_DIR}/1_extracted_rss.json',
			callback=lambda output: self._validate_output_extract(output, None),
			verbose=True,
			max_retries=1,			
		)

# -----------------------------------
# Group similar agents and tasks
# -----------------------------------

	#@agent
	def group_similar_content_technician(self) -> Agent:

		# Récupérer l'objet outil
		tool1 = self.group_similar_articles_tool
		# Configurer l'attribut result_as_answer directement sur l'objet
		tool1.result_as_answer = True

		llm_config = LLM(
			model="openai/gpt-4.1-mini",
			max_completion_tokens=32000,
			api_key=os.getenv("OPENAI_API_KEY", ""),
		)

		# Passage par une variable intermédiaire.
		# Sino la config LLM  passé en paramètre n'est pas utilisé (même avec le use_local_llm qui n'est pas documenté à ce jour)
		# Tous les points d'entrée indirects (comme config=... ou ChatLiteLLM) sont supprimés et on fourni directement 
		# un LLM LangChain (ChatOpenAI) à CrewAI sans passer par son système interne (crewai.llm → litellm).
		agent_config = self.agents_config["similar_content_technician"]

		agent = Agent(
			role=agent_config["role"],
			goal=agent_config["goal"],
			backstory=agent_config["backstory"],
			llm=llm_config,
			use_local_llm=True,     # 👈 Si jamais tu veux le forcer explicitement
			verbose=True,
			tools=[tool1],
			output_json=ArticlesFeeds,
			allow_delegation=False
		)

		return agent

	#@task
	def group_similar_content_task(self) -> Task:
		return Task(
			config=self.tasks_config['group_similar_content_task'],
			agent=self.group_similar_content_technician(),
			output_pydantic=ArticlesFeeds,
			output_file=f'{self.GENERATED_DIR}/5_1_save_similar_content.json',
			inputs={
					# Le flattering automatique du contenu de la varable site pour utilise les clés dans les task
					#fonctionne si celles-ci sont correctement nommées (pas de "-" mais des "_")
					"site": self.site, # pour le faire apparaître dans le prompt ou args
					#"similarity_threshold": 0.91,  # ✅ Pour passser la valeur par défaut sinon CrewAI ne voit pas que c'est une valeur optionnelle
					# Sinon on peut aussi passer directement les variables mais c'est plus lourd
					#"number_of_articles_to_keep": self.site["number_of_articles_to_keep"],
					#"revelant_topics": self.site["revelant_topics"],
					#"persona_target": self.site["persona_target"],
					#"blog_name": self.site["blog_name"],
					},
			context=[self.extract_rss_task_all_in_one()],
			#callback=lambda output: self._validate_output_extract(output, self.enrich_article_entities_task())
			#callback=lambda output: print("🟢 select_articles_task output size:", len(json.loads(output.raw).get("sources", [])))
			#callback=lambda output: print(
			#	f"🟢 RAW output size: {len(output.raw)}\n🟢 RAW output: {output.raw}"
			#)
			callback=self._group_similar_callback,
		)

# -----------------------------------
# Researcher agent and task
# -----------------------------------
	#@agent
	def news_researcher(self) -> Agent:
		# Récupérer l'objet outil
		tool1 = self.get_articles_from_feeds
		# Configurer l'attribut result_as_answer directement sur l'objet
		tool1.result_as_answer = True		

		#tool2 = self.get_content_from_url_selenium
		# Configurer l'attribut result_as_answer directement sur l'objet
		#tool2.result_as_answer = True		

		return Agent(
			config=self.agents_config["news_researcher"],
			verbose=True,
			tools=[tool1],
			#In sequential processes, if an agent has allow_delegation set to True, they can delegate tasks to other agents in the crew. 
			# This feature is automatically set up when there are multiple agents in the crew.
			allow_delegation=False
		)

	#@task
	def extract_rss_task(self) -> Task:
		return Task(
			config=self.tasks_config['extract_rss_task'],
			agent=self.news_researcher(), 			
			output_pydantic=ArticlesFeeds,
			#output_format=OutputFormat.RAW,			
			output_file=f'{self.GENERATED_DIR}/1_extracted_rss.json',
			callback=lambda output: self._validate_output_extract(output, None),
			verbose=True,
			max_retries=1,			
		)
			
# -----------------------------------
# Content extractor agent and task
# -----------------------------------
	#@agent
	def content_extractor(self) -> Agent:
		# Récupérer l'objet outil
		tool = self.get_content_from_article
		# Configurer l'attribut result_as_answer directement sur l'objet
		tool.result_as_answer = True		

		return Agent(
			config=self.agents_config["content_extractor"],
			verbose=True,
			tools=[tool],
			allow_delegation=False,
			#max_iter=1,
		)

	#@task
	def extract_content_task(self) -> Task:
		return Task(
			config=self.tasks_config['extract_content_task'],
			agent=self.content_extractor(), 			
			output_pydantic=ArticlesFeeds,
			output_file=f'{self.GENERATED_DIR}/2_extracted_content.json',
			#context=[self.extract_rss_task()],
			callback=lambda output: self._validate_output_extract(output, self.extract_rss_task()),
		)

# -----------------------------------
# Web content scrapper agent and task
# -----------------------------------
	#@agent
	def web_content_scrapper(self) -> Agent:
		# Récupérer l'objet outil
		tool = self.get_content_from_selenium
		# Configurer l'attribut result_as_answer directement sur l'objet
		tool.result_as_answer = True		

		return Agent(
			config=self.agents_config["web_content_scrapper"],
			verbose=True,
			tools=[tool],
			allow_delegation=False,
			#max_iter=1,
	)

	#@task
	def web_content_scrapper_task(self) -> Task:
		return Task(
			config=self.tasks_config['web_content_scrapper_task'],
			agent=self.web_content_scrapper(),  			
			output_pydantic=ArticlesFeeds,
			output_file=f'{self.GENERATED_DIR}/3_extracted_selenium_content.json',
			#context=[self.extract_rss_task(),self.extract_content_task()],
			callback=lambda output: self._validate_output_extract(output, self.extract_content_task()),			
		)

# -----------------------------------
# Summary content agent and task
# -----------------------------------
	#@agent
	def summary_content(self) -> Agent:
		# Récupérer l'objet outil
		tool = self.summary_content_tool
		# Configurer l'attribut result_as_answer directement sur l'objet
		tool.result_as_answer = True		

		return Agent(
			config=self.agents_config["summary_writer"],
			verbose=True,
			tools=[tool],
			allow_delegation=False,
			#max_iter=1,
	)

	#@task
	def summary_content_task(self) -> Task:
		return Task(
			config=self.tasks_config['summary_content_task'],
			agent=self.summary_content(),  			
			output_pydantic=ArticlesFeeds,
			output_file=f'{self.GENERATED_DIR}/4_extracted_summary_content.json',
			#context=[self.extract_rss_task(),self.extract_content_task(),self.web_content_scrapper_task()],
			callback=lambda output: self._validate_output_extract(output, self.web_content_scrapper_task())
		)

# -----------------------------------
# NER agent and task
# -----------------------------------
	@agent
	def entity_enricher(self) -> Agent:
		return Agent(
			config=self.agents_config["entity_enricher"],
			verbose=True,
			output_json=ArticlesFeeds,
			allow_delegation=False,
			#max_iter=1,
		)

	@task
	def enrich_article_entities_task(self) -> Task:
		return Task(
			description=(
					"Enrichis l'article fourni avec les entités extraites depuis son contenu.\n\n"
					"Analyse le champ 'content' et complète les champs 'persons', 'companies' et 'topics'.\n"
					"Ne modifie aucun autre champ."
				),
			expected_output="Retourne un objet ArticleFeed JSON enrichi",			
			config=self.tasks_config['enrich_article_entities_task'],
			agent=self.entity_enricher(), 		
			output_pydantic=ArticlesFeeds,
			output_file=f'{self.GENERATED_DIR}/41_ner_articles.json',
			#context=[self.extract_rss_task(),self.extract_content_task(),self.web_content_scrapper_task(),self.summary_content_task()],			
			callback=lambda output: self._validate_output_extract(output, self.extract_rss_task_all_in_one())
		)

# -----------------------------------
# Editor agent and task
# -----------------------------------
	@agent
	def editor(self) -> Agent:

		llm_config = LLM(
			model="openai/gpt-4.1-mini",
			max_completion_tokens=32000,
			api_key=os.getenv("OPENAI_API_KEY", ""),
		)

		# Passage par une variable intermédiaire.
		# Sino la config LLM  passé en paramètre n'est pas utilisé (même avec le use_local_llm qui n'est pas documenté à ce jour)
		# Tous les points d'entrée indirects (comme config=... ou ChatLiteLLM) sont supprimés et on fourni directement 
		# un LLM LangChain (ChatOpenAI) à CrewAI sans passer par son système interne (crewai.llm → litellm).
		agent_config = self.agents_config["editor"]

		agent = Agent(
		role=agent_config["role"],
		goal=agent_config["goal"],
		backstory=agent_config["backstory"],
		llm=llm_config,
		use_local_llm=True,     # 👈 Si jamais tu veux le forcer explicitement
		verbose=True,
		output_json=ArticlesFeeds,
		)

		return agent

	def _group_similar_callback(self, output):
		"""Callback de group_similar_content_task : écrit toujours 5_1_save_similar_content.json.
		Si le LLM retourne du JSON corrompu (ex: prompt injection depuis un article),
		retombe sur le fichier 1_extracted_rss.json de la tâche précédente."""
		final_path = os.path.join(self.GENERATED_DIR, "5_1_save_similar_content.json")
		fallback_path = os.path.join(self.GENERATED_DIR, "1_extracted_rss.json")

		raw = output.raw if output and hasattr(output, "raw") else ""
		log_emoji("🟢", f"group_similar_callback appelé — raw size={len(raw)}")

		articles = None
		if raw:
			articles = self._coerce_to_articles_feeds(raw)
			if articles is not None:
				log_emoji("✅", f"group_similar_callback : {len(articles.sources)} articles parsés depuis output.raw")

		if articles is None:
			log_emoji("⚠️", f"group_similar_callback : output.raw invalide — fallback sur {fallback_path}", "warning")
			try:
				with open(fallback_path, "r", encoding="utf-8") as f:
					articles = self._coerce_to_articles_feeds(f.read())
				if articles is not None:
					log_emoji("✅", f"group_similar_callback : {len(articles.sources)} articles chargés depuis fallback")
			except Exception as e:
				log_emoji("❌", f"group_similar_callback : fallback introuvable : {e}", "error")

		if articles is None:
			log_emoji("❌", "group_similar_callback : aucune source valide — fichier non écrit", "error")
			return

		try:
			with open(final_path, "w", encoding="utf-8") as f:
				f.write(articles.model_dump_json(indent=2))
			log_emoji("✅", f"group_similar_callback : {len(articles.sources)} articles écrits dans {final_path}")
		except Exception as e:
			tb = traceback.format_exc()
			log_emoji("❌", f"group_similar_callback : impossible d'écrire {final_path} : {e}\n{tb}", "error")

	def _select_articles_callback(self, output):
		"""Callback de select_articles_task : écrit toujours 5_selected_articles.json
		même si output_pydantic a échoué, et log les articles sélectionnés."""
		final_path = os.path.join(self.GENERATED_DIR, "5_selected_articles.json")

		# Log toujours le raw pour diagnostic
		raw = output.raw if output and hasattr(output, "raw") else ""
		log_emoji("🟢", f"select_articles_callback appelé — GENERATED_DIR={self.GENERATED_DIR} | raw size={len(raw)}")
		log_emoji("🟢", f"select_articles_callback RAW (500 premiers chars): {raw[:500]}")

		if not raw:
			log_emoji("❌", "select_articles_callback : output.raw est vide — task probablement en échec", "error")
			return

		try:
			articles = self._coerce_to_articles_feeds(raw)
			if articles is None:
				log_emoji("❌", "select_articles_callback : _coerce_to_articles_feeds a retourné None", "error")
				return

			# Réinjection accept/reject depuis le cache (le LLM ne les conserve pas)
			articles = self._reinject_feedback_links(articles)

			with open(final_path, "w", encoding="utf-8") as f:
				f.write(articles.model_dump_json(indent=2))
			log_emoji("✅", f"select_articles_callback : {len(articles.sources)} articles écrits dans {final_path}")
		except Exception as e:
			tb = traceback.format_exc()
			log_emoji("❌", f"select_articles_callback : impossible d'écrire {final_path} : {e}\n{tb}", "error")

	@task
	def select_articles_task(self) -> Task:
		return Task(
			config=self.tasks_config['select_articles_task'],
			agent=self.editor(), 		
			output_pydantic=ArticlesFeeds,
			output_file=f'{self.GENERATED_DIR}/5_selected_articles.json',
			inputs={
					# Le flattering automatique du contenu de la varable site pour utilise les clés dans les task 
					#fonctionne si celles-ci sont correctement nommées (pas de "-" mais des "_")
					"site": self.site, # pour le faire apparaître dans le prompt ou args
					# Sinon on peut aussi passer directement les variables mais c'est plus lourd
					#"number_of_articles_to_keep": self.site["number_of_articles_to_keep"],
					#"revelant_topics": self.site["revelant_topics"],
					#"persona_target": self.site["persona_target"],
					#"blog_name": self.site["blog_name"],					
					},			
			#context=[self.extract_rss_task(),self.extract_content_task(),self.web_content_scrapper_task(),self.summary_content_task()],			
			#callback=lambda output: self._validate_output_extract(output, self.enrich_article_entities_task())
			#callback=lambda output: print("🟢 select_articles_task output size:", len(json.loads(output.raw).get("sources", [])))
			callback=self._select_articles_callback
		)

# -----------------------------------
# Save Hash task
# -----------------------------------
	# Not Used → Silent generic agent
	@agent
	def hash_registry_technician(self) -> Agent:

		# Récupérer l'objet outil
		tool = self.save_sent_hash_tool
		tool.result_as_answer = True  # ✅ important !

		return Agent(
			config=self.agents_config["hash_registry_technician"],
			tools=[tool],
			verbose=True,
			output_json=ArticlesFeeds
		)

	@task
	def save_sent_hash_task(self) -> Task:
		def call_tool_manually(output):
			site = self.site
			print(" (✋ 🖐️ 👋 🫱  Appel manuel de l'outil de sauvegarde des clés envoyées...")

			articles_feed = None

			# 1er choix : utiliser l'output brut du task context (select_articles_task)
			#   évite de dépendre du fichier 5_selected_articles.json qui peut être périmé
			#   si le output_pydantic parsing a échoué et que le fichier n'a pas été mis à jour
			try:
				raw = output.raw if output and hasattr(output, "raw") else None
				if raw:
					articles_feed = self._coerce_to_articles_feeds(raw)
					if articles_feed and articles_feed.sources:
						print(f"✅ Articles lus depuis le context output ({len(articles_feed.sources)} articles)")
			except Exception as e:
				print(f"⚠️ Impossible de lire depuis le context output : {e}")
				articles_feed = None

			# Fallback : lire depuis le fichier 5_selected_articles.json
			if not articles_feed or not articles_feed.sources:
				final_path = os.path.join(site['cache_generated_dir'], "5_selected_articles.json")
				try:
					with open(final_path, "r", encoding="utf-8") as f:
						json_data = json.load(f)
					articles_feed = ArticlesFeeds.model_validate(json_data)
					print(f"📂 Articles lus depuis le fichier ({len(articles_feed.sources)} articles)")
				except Exception as e:
					print(f"⚠️ Impossible de lire depuis le fichier : {e}")
					articles_feed = ArticlesFeeds(title="", description="", sources=[])

			# Ecriture du fichier des hash envoyés dans le dossier de cache cache_hash_sent_dir
			return _save_sent_hash_tool(site['cache_hash_sent_dir'], articles_feed)

		return Task(
			config=self.tasks_config['save_sent_hash_task'],
			agent=self.silent_agent(),  # 👈 Désactive l'agent, car inutile ici
			output_file=f'{self.GENERATED_DIR}/5_1_save_sent_hash.json',
			inputs={"site": self.site},
			context=[self.select_articles_task()],
			callback=call_tool_manually
		)

	def save_sent_hash_task_std(self) -> Task:
		return Task(
			config=self.tasks_config['save_sent_hash_task'],
			agent=self.hash_registry_technician(), 		
			context=[self.select_articles_task()],	
			#inputs={"cache_hash_sent_dir": self.site['cache_hash_sent_dir']},
			output_file=f'{self.GENERATED_DIR}/5_1_save_sent_hash.json',
			callback=lambda output: self._validate_output_extract(output, self.select_articles_task())
		)

# -----------------------------------
# Pre-check agent and task
# -----------------------------------
	@agent
	def precheck_agent(self) -> Agent:
		return Agent(
			config=self.agents_config["precheck_agent"], 
			verbose=True
		)

	@task
	def precheck_task(self) -> Task:
		def run_check(output):
			if output:
				try:
					articles = self._coerce_to_articles_feeds(output.raw)
					return self.validate_articlesfeeds_completeness(articles)
				except Exception as e:
					return f"❌ Erreur lors de la validation : {e}"
			return "❌ Aucun contenu reçu en entrée."

		return Task(
			config=self.tasks_config['precheck_task'],
			agent=self.precheck_agent(),
			output_file=f'{self.GENERATED_DIR}/5_2_precheck_articles.json',
			context=[self.select_articles_task()],
			callback=run_check,
			verbose=True
		)

# -----------------------------------
# Nettoyeur agent and task	
# -----------------------------------
	@agent
	def normalize_articles(self) -> Agent:
		return Agent(
			config=self.agents_config["data_cleaner"],
			verbose=True,
			#max_iter=1,
		)

	@task
	def normalize_articles_task(self) -> Task:
		return Task(
			config=self.tasks_config['normalize_articles_task'],
			agent=self.normalize_articles(), 			
			output_pydantic=ArticlesFeeds,
			output_file=f'{self.GENERATED_DIR}/5_3_normalized_articles.json',			
		)

# -----------------------------------
# Formatter agent and task	
# -----------------------------------
#	@agent
	def formatter(self) -> Agent:
		# Définition du LLM avec max_tokens personnalisé

		llm_config = LLM(
			model="openai/gpt-4.1",
			max_completion_tokens=32000,
			api_key=os.getenv("OPENAI_API_KEY", ""),
		)

		# Passage par une variable intermédiaire.
		# Sino la config LLM  passé en paramètre n'est pas utilisé (même avec le use_local_llm qui n'est pas documenté à ce jour)
		# Tous les points d'entrée indirects (comme config=... ou ChatLiteLLM) sont supprimés et on fourni directement 
		# un LLM LangChain (ChatOpenAI) à CrewAI sans passer par son système interne (crewai.llm → litellm).
		agent_config = self.agents_config["formatter"]
		# Pour les tests
		if False:
			agent = Agent(
					role="Formateur Markdown",
					goal="Créer des synthèses structurées en markdown",
					backstory="Tu es un assistant markdown rigoureux et structuré.",
					llm=llm_config,
					verbose=True,
					use_local_llm=True  # ✅ Ici ça marche enfin
				)
		else:
			agent = Agent(
			role=agent_config["role"],
			goal=agent_config["goal"],
			backstory=agent_config["backstory"],
			llm=llm_config,
			use_local_llm=True,     # 👈 Si jamais tu veux le forcer explicitement
			verbose=True
			)

		return agent

#	@task
	def format_task(self) -> Task:
		def _format_callback(output):
			final_path = os.path.join(self.GENERATED_DIR, "6_final_result.md")
			raw = output.raw if output and hasattr(output, "raw") else ""
			log_emoji("🟢", f"format_task callback — raw size={len(raw)} | path={final_path}")

			if raw:
				try:
					with open(final_path, "w", encoding="utf-8") as f:
						f.write(raw)
					log_emoji("✅", f"format_task : {len(raw)} chars écrits dans {final_path}")
				except Exception as e:
					log_emoji("❌", f"format_task : impossible d'écrire {final_path} : {e}\n{traceback.format_exc()}", "error")
			else:
				log_emoji("❌", "format_task : output.raw vide — formatter n'a rien produit", "error")

		return Task(
			config=self.tasks_config['format_task'],
			agent=self.formatter(),
			#output_pydantic=Report,
			expected_output="A markdown report file",
			output_file=f'{self.GENERATED_DIR}/6_final_result.md',
			inputs={"site": self.site},
			#context=[self.extract_rss_task(),self.extract_content_task(),self.web_content_scrapper_task(),self.summary_content_task(),self.select_articles_task()],
			callback=_format_callback
		)
	
# -----------------------------------
# TOC injector agent and task
# -----------------------------------
	@agent
	def markdown_technician(self) -> Agent:

		llm_config = LLM(
			model="openai/gpt-4.1-mini",
			max_completion_tokens=32000,
			api_key=os.getenv("OPENAI_API_KEY", ""),
		)

		agent_config = self.agents_config["markdown_technician"]

		agent = Agent(
		role=agent_config["role"],
		goal=agent_config["goal"],
		backstory=agent_config["backstory"],
		llm=llm_config,
		use_local_llm=True,     # 👈 Si jamais tu veux le forcer explicitement
		verbose=True
		)

		return agent

	@task
	def inject_toc_task(self) -> Task:

		def call_tool_manually(output):
			site = self.site
			print(" (✋🖐️👋🫱 Appel manuel de l'outil d'injection de sommaire...")
			return _inject_toc_tool(site['cache_generated_dir'])

		return Task(
			config=self.tasks_config['inject_toc_task'],
			agent=self.silent_agent(),  # 👈 Désactive l'agent, car inutile ici
			output_file=f'{self.GENERATED_DIR}/7_gmail_sent.json',
			inputs={"site": self.site},
			context=[self.format_task()],
			callback=call_tool_manually
		)


	def inject_toc_task_std(self) -> Task:

		# Récupérer l'objet outil
		tool =  self.inject_toc_tool
		# Configurer l'attribut result_as_answer directement sur l'objet
		tool.result_as_answer = True		

		return Task(
			config=self.tasks_config['inject_toc_task'],
			agent=self.markdown_technician(),
			tools=[tool],		
			output_file=f'{self.GENERATED_DIR}/6_final_result_with_toc.md',
			context=[self.format_task()],  # dépend de la sortie du formatteur
			callback=lambda output: self._validate_output_extract(output, self.format_task())
		)

# -----------------------------------
# Email agent and task
# Passage par un agent sans traitement via le LLM.
# Sinon celui-ci ne va pas envoyer le mail et va faire comme s'il avait été envoyé en hallucinant une réponse.
# Etrangement cela fonctionnait avant. Même en forcant l'utilisation du tool dans la description de la tâche et dans la config de l'agent (tool as result + used_tools).
# -----------------------------------

	# Not Used → Silent generic agent
	@agent
	def emailer(self) -> Agent:

		return Agent(
			config=self.agents_config["emailer"],
			verbose=True,
			#output_json=ArticlesFeeds,
			#max_iter=1,
		)

	@task
	def email_task(self) -> Task:
		from buzz_weekly_crew.tools.gmail_tools import _send_markdown_email

		def call_tool_manually(output):
			site = self.site
			log_emoji("✋", "Appel manuel de l'outil Gmail...")

			generated_dir = site['cache_generated_dir']
			final_path = os.path.join(generated_dir, "6_final_result_with_toc.md")
			fallback_path = os.path.join(generated_dir, "6_final_result.md")

			# Lecture du markdown — priorité au fichier avec TOC, fallback sans TOC
			markdown_body = ""
			if os.path.exists(final_path):
				with open(final_path, "r", encoding="utf-8") as f:
					markdown_body = f.read()
				log_emoji("📄", f"Markdown lu depuis {final_path} ({len(markdown_body)} chars)")
			elif os.path.exists(fallback_path):
				with open(fallback_path, "r", encoding="utf-8") as f:
					markdown_body = f.read()
				log_emoji("⚠️", f"TOC manquant — fallback sur {fallback_path} ({len(markdown_body)} chars)", "warning")
			else:
				log_emoji("❌", f"Aucun fichier markdown trouvé : {final_path} ni {fallback_path}", "error")
				raise FileNotFoundError(f"Rapport markdown introuvable : {final_path}")

			result = _send_markdown_email(
				sender=site["email_sender"],
				to=site["email_to"],
				cc=site["email_cc"],
				subject=f"Daily dose de veille sectorielle 😎🚀 pour {site['blog_name']}",
				markdown_body=markdown_body
			)
			log_emoji("✅", f"Email envoyé avec l'ID : {result}")
			return {"id": result}

		return Task(
			config=self.tasks_config['email_task'],
			agent=self.silent_agent(),  # 👈 Désactive l'agent, car inutile ici
			output_file=f'{self.GENERATED_DIR}/7_gmail_sent.json',
			inputs={"site": self.site},
			context=[self.inject_toc_task()],
			callback=call_tool_manually
		)
	
	def email_task_std(self) -> Task:

		# Récupérer l'objet outil
		tool =  GmailTools.send_markdown_email_via_gmail
		# Configurer l'attribut result_as_answer directement sur l'objet
		tool.result_as_answer = True		

		return Task(
			config=self.tasks_config['email_task'],
			agent=self.emailer(), 	
			tools=[tool],
			used_tools=True,		
			output_file=f'{self.GENERATED_DIR}/7_gmail_sent.json',
			inputs={
						"site": self.site, # pour le faire apparaître dans le prompt ou args
					},			
			#context=[self.inject_toc_task()],  # 👈 dépendance explicite
			context=[self.format_task()],  # 👈 dépendance explicite
			#callback=lambda output: self._validate_output_extract(output, self.inject_toc_task())
			callback=lambda output: print("📬 Email task output:", output.raw)
		)

	"""
	"""
	def _reinject_feedback_links(self, articles: "ArticlesFeeds") -> "ArticlesFeeds":
		"""Réinjecte les champs accept/reject depuis le cache news.

		Le LLM de sélection ne conserve pas les champs techniques dans sa réponse JSON.
		On reconstruit le lien en matchant par hash depuis cache/*/news/*.json.
		Les articles sans hash ou sans fichier cache correspondant sont laissés inchangés.
		"""
		cache_dir = self.site.get("cache_news_dir", "") or os.path.join(self.site.get("cache_dir", ""), "news")
		if not cache_dir or not os.path.isdir(cache_dir):
			log_emoji("⚠️", f"_reinject_feedback_links : cache_dir introuvable ({cache_dir})", "warning")
			return articles

		# Construire l'index hash -> {accept, reject} depuis le cache
		cache_index: dict = {}
		for filepath in glob.glob(os.path.join(cache_dir, "*.json")):
			try:
				with open(filepath, encoding="utf-8") as f:
					cached = json.load(f)
				h = cached.get("hash", "")
				if h:
					cache_index[h] = {
						"accept": cached.get("accept", ""),
						"reject": cached.get("reject", ""),
					}
			except Exception:
				pass

		injected = 0
		for article in articles.sources:
			h = getattr(article, "hash", "") or ""
			if h and h in cache_index:
				cached_fields = cache_index[h]
				if not article.accept and cached_fields["accept"]:
					article.accept = cached_fields["accept"]
					injected += 1
				if not article.reject and cached_fields["reject"]:
					article.reject = cached_fields["reject"]

		log_emoji("🔗", f"_reinject_feedback_links : {injected}/{len(articles.sources)} liens réinjectés depuis {cache_dir}")
		return articles

	@staticmethod
	def _coerce_to_articles_feeds(raw: str) -> "ArticlesFeeds | None":
		"""Parse une chaîne JSON en ArticlesFeeds.
		Gère :
		- JSON enveloppé dans des backticks markdown (```json ... ```)
		- Liste directe (sources) au lieu de l'objet complet
		- Texte parasite avant/après le JSON (ex: explication du LLM)
		- Représentation Python littérale ({'a': 1}) en secours
		- Réponse non-JSON (code, texte libre) -> retourne None avec log
		"""
		if not raw:
			return None

		stripped = raw.strip()

		# Strip backticks markdown
		if stripped.startswith("```"):
			lines = stripped.splitlines()
			inner_lines = lines[1:-1] if lines[-1].strip() == "```" else lines[1:]
			stripped = "\n".join(inner_lines).strip()

		def _try_parse(s: str):
			try:
				data = json.loads(s)
			except json.JSONDecodeError:
				data = ast.literal_eval(s)
			if isinstance(data, list):
				data = {"title": "", "description": "", "sources": data}
			return ArticlesFeeds.model_validate(data)

		# Tentative 1 : parse direct
		try:
			return _try_parse(stripped)
		except Exception:
			pass

		# Tentative 2 : extraire le premier bloc JSON valide dans le texte
		for pattern in (r'\{[\s\S]*\}', r'\[[\s\S]*\]'):
			match = re.search(pattern, stripped)
			if match:
				try:
					return _try_parse(match.group())
				except Exception:
					continue

		# Aucun JSON valide trouvé
		log_emoji("❌", f"_coerce_to_articles_feeds : JSON invalide — raw[:300]={stripped[:300]}", "error")
		return None

	def _validate_output_extract(self, output, previous_task):
		input_data = previous_task.output.raw if previous_task and previous_task.output else None
		output_data = output.raw if output else None

		inputObj = None
		outputObj = None
		try :
			if input_data!=None:
				inputObj = self._coerce_to_articles_feeds(input_data)

			if output_data!=None:
				outputObj = self._coerce_to_articles_feeds(output_data)
			if(inputObj!=None ):
				sizeInput= len(inputObj.sources)		

			if(outputObj!=None):
				sizeOutput= len(outputObj.sources)

			input_titles= None
			output_titles = None
			lost_titles = None
			if(inputObj!=None ):
				input_titles = set(a.title for a in inputObj.sources)

			if(outputObj!=None):
				output_titles = set(a.title for a in outputObj.sources)

			if(input_titles!=None and output_titles!=None):
				lost_titles = input_titles - output_titles

			if lost_titles:
				print("⚠️ Articles perdus entre input et output :")
				for title in lost_titles:
					print(f"- {title}")

			test="ok"		

		except Exception as e:
			print (f"{e}")
			pass

########################
# Tools
########################

	@tool("get_articles_from_feeds") 
	def get_articles_from_feeds(rss_feeds_str: str,  articles_by_feed: int = 3, delta_days: int =3 ) -> str:
		"""
		Extract articles from RSS feeds provided in a comma-separated string.
		The 'take' parameter define how many articles are extracted by feed.
		"""
		rss_feeds = [feed.strip() for feed in rss_feeds_str.strip().split(',')]
		all_articles = ArticlesFeeds(sources=[])

		for feed in rss_feeds:
			try:
				subsetElementsFeed = BrowserTools.get_article_links(feed, articles_by_feed)
				for elementFeed in tqdm(subsetElementsFeed, desc=f"- Loading articles for feed {feed} and get {articles_by_feed} elements"):

					# Compute unique hash based on link
					hash_key = hashlib.md5(elementFeed.link.encode("utf-8")).hexdigest()
					cache_file_path = os.path.join(CACHE_DIR, f"{hash_key}.json")

					dateContent=elementFeed.pubDate if 'pubDate' in elementFeed else elementFeed.published if 'published' in elementFeed else elementFeed.updated 

					if(BrowserTools.date_diff_exceeds_rss(dateContent,delta_days) ):
						jsonObj= None
						articleFeed= None

						# Vérifier si le cache existe pour cet article
						try:
							if os.path.exists(cache_file_path):
								with open(cache_file_path, "r", encoding="utf-8") as jsonFile:
									jsonObj = json.load(jsonFile)
									if jsonObj!=None:
										articleFeed = ArticleFeed.model_validate(jsonObj)
						except Exception as e:
							print(f"Erreur lors de la lecture du fichier cache {cache_file_path} : {e}")

						# Si le cache n'existe pas ou est vide, on le crée

						if jsonObj==None:

							# Converting the article to a JSON string
							articleFeed= ArticleFeed(
								title=elementFeed.title,
								link=elementFeed.link,
								description=elementFeed.description,
								publish_date=elementFeed.pubDate if 'pubDate' in elementFeed else elementFeed.updated,
								content="",
								hash=hash_key,
								site_name=extraire_nom_site(elementFeed.link),
								persons=[],
								companies=[],
								topics=[],
								source_name="feed",  # Type de source : feed RSS
								source_query=feed    # URL complète du feed RSS
								)

							# Sauvegarder dans le cache
							with open(cache_file_path, "w", encoding="utf-8") as jsonFile:
								json.dump(articleFeed.model_dump(), jsonFile, indent=4, ensure_ascii=False)
								# Ou via
								#jsonFile.write(articleFeed.model_dump_json(indent=4))

						# Adding the article to the pydantic object
						all_articles.sources.append(articleFeed)

			except Exception as e:
				print(f"Erreur : {e}")
				pass
	 
		convertToStr=all_articles.model_dump_json()    
		return convertToStr

	@tool("get_content_from_article") 
	def get_content_from_article(articles_feed: ArticlesFeeds, activate_crawl_content: bool = False ) -> str:
		"""
		articles_feed (ArticlesFeeds instance) is passed as input.

		Try to populate the content member for each element in articles_feed source (list of ArticleFeed).
		Return articles_feed with the content populated.
		After first try, if the content is still empty, don't retry.
		"""
		articles_feed_instance = None
		try:
			articles_feed_instance = _coerce_articles_feeds(articles_feed)
		except Exception as e:
			print(f"Validation error: {e}")

		try:
			sizeInput=len(articles_feed_instance.sources) if articles_feed_instance else 0
			loop=1
			for i, article_feed in enumerate(articles_feed_instance.sources):
				try:

					# Vérifier si le cache existe pour cet article
					hash_key = hashlib.md5(article_feed.link.encode("utf-8")).hexdigest()
					cache_file_path = os.path.join(CACHE_DIR, f"{hash_key}.json")

					# Si le cache existe, on le charge
					if os.path.exists(cache_file_path):
						with open(cache_file_path, "r", encoding="utf-8") as jsonFile:
							jsonObj = json.load(jsonFile)
							if jsonObj!=None:
								article_feed = ArticleFeed.model_validate(jsonObj)
								articles_feed_instance.sources[i] = article_feed

					if (activate_crawl_content and (len(article_feed.content)) == 0):

						content, _ =BrowserTools.read_website(article_feed.link)
						if  not ("access denied" in content.lower() or "error" in content.lower() or "radware" in content.lower() or "captcha" in content.lower() ):
						
							#summary = tools_litellm.litellm_summarize_text(content, 
							#                                                model_name=local_model_name, 
							#                                                model_window_size=local_model_max_token,
							#                                                base_url=local_api_base)
							# Conserver le résumé dans le cache
							#article_feed.content = summary
							article_feed.content = content
							
							try:
								# Sauvegarder le contenu résumé dans le cache
								hash_key = hashlib.md5(article_feed.link.encode("utf-8")).hexdigest()
								cache_file_path = os.path.join(CACHE_DIR, f"{hash_key}.json")

								with open(cache_file_path, "w", encoding="utf-8") as jsonFile:
									json.dump(article_feed.model_dump(), jsonFile, indent=4, ensure_ascii=False)
							except Exception as e:
								print(f"Erreur lors de l'écriture du fichier en cache {cache_file_path} : {e}")
					loop=loop+1
				except Exception as e:
					print (f"Erreur lors de la récupération du contenu de l'article.")
					pass
		except Exception as e:
			print (f"Erreur lors de la récupération du contenu de l'article.")

		sizeOutput=len(articles_feed_instance.sources) if articles_feed_instance else 0
		if(sizeInput!=sizeOutput or sizeInput!=loop-1):
			print(f"Incohérence sur les valeurs de taille entre l'entrée et la sortie : {sizeInput} vs {sizeOutput} vs {loop}")

		#return articles_feed
		convertToStr=articles_feed_instance.model_dump_json()    
		return convertToStr

	@tool("get_rss_from_url_selenium")
	def get_content_from_url_selenium (url : str) -> str: 
		"""
		Get content with Selenium for the url passed as input and format to return the content as RSS 2 feed.
		"""
		
		return ""

	@tool("get_content_from_selenium") 
	def get_content_from_selenium(articles_feed: ArticlesFeeds ) -> str:
		"""
		articles_feed (ArticlesFeeds instance) is passed as input.
		Try to populate the content member for each element in articles_feed source (list of ArticleFeed) by scrapping url with Selenium.
		Return the ArticlesFeeds instance with the content populated.
		After first try, if the content is still empty, don't retry.
		"""
		text_content=""

		articles_feed_instance = None
		try:
			articles_feed_instance = _coerce_articles_feeds(articles_feed)
		except Exception as e:
			print(f"Validation error: {e}")

		try:
			sizeInput=len(articles_feed_instance.sources) if articles_feed_instance else 0
			loop=1
			for i, article_feed in enumerate(articles_feed_instance.sources):
				try:
					# Si la taille d'origne est inférieure à 20 caractères, on remplace par le texte nettoyé
					# Ou si le contenu est une détection d'accès bloqué
					if ( 
						(len(article_feed.content) <= 20) or \
						"access denied" in article_feed.content.lower() or \
						"error" in article_feed.content.lower() or \
						"radware" in article_feed.content.lower() or \
						"captcha" in article_feed.content.lower() \
						): 	

						html_source = BrowserTools.get_content_from_url_selenium(article_feed.link)
						# Récupération du contenu exécuté par le browser (rendu client après exécution du js)
						# Pb avec la CMP
						#html_rendered = browser.execute_script("return document.getElementsByTagName('html')[0].innerHTML")

						# Parser le HTML
						soup = BeautifulSoup(html_source, "html.parser",from_encoding="utf-8")
						text_content1 = soup.get_text(separator=' ', strip=True)

						# Supprimer par identifiants spécifiques avec une fonction lambda
						for element in soup.find_all(lambda tag: tag.get('id') in ['didomi-host']):
							element.decompose()
						text_content2 = soup.get_text(separator=' ', strip=True)

						# Supprimer les éléments de navigation
						# Supprimer par balises spécifiques avec une fonction lambda
						for element in soup.find_all(lambda tag: tag.name in ['header', 'footer', 'nav']):
							element.decompose()
						text_content3 = soup.get_text(separator=' ', strip=True)

						# Supprimer par classes spécifiques
						for element in soup.find_all(class_=lambda x: x in ['agfHeader', 'agfFooter']):
							element.decompose()
						text_content4 = soup.get_text(separator=' ', strip=True)

						# ###################
						# Partial Matching
						# ###################
						#  On tag name
						# Liste des balises à rechercher (en minuscules)
						tags_to_search = ['header', 'footer', 'nav']

						# Supprimer les éléments dont la balise est dans la liste (insensible à la casse)
						for element in soup.find_all(lambda tag: tag.name.lower() in tags_to_search):
							element.decompose()
						text_content5 = soup.get_text(separator=' ', strip=True)

						#  On class 
						# Liste des classes à rechercher
						classes_to_search = ['header', 'footer', 'breadcrumb', 'tags','aside', 'panel', 'event','pub','ads','page-below','social', 'date','avatar']
						# Supprimer les éléments dont la classe est dans la liste (insensible à la casse)
						for element in soup.find_all(class_=lambda x: x and any(cls.lower() in x.lower() for cls in classes_to_search)):
							element.decompose()
						text_content6 = soup.get_text(separator=' ', strip=True)

						# On Ids
						ids_to_search = ['didomi']

						# Supprimer les éléments dont l'identifiant est dans la liste (insensible à la casse)
						for element in soup.find_all(lambda tag: tag.get('id') and tag.get('id').lower() in ids_to_search):
							element.decompose()
						text_content7 = soup.get_text(separator=' ', strip=True)

						# Alternative: identifier directement le contenu principal
						#main_content = soup.find('main') or soup.find('article') or soup.find(id='content') or soup.find(class_='content')

						# Extraire le texte utile
						#if main_content:
						#    text_content = main_content.get_text(separator=' ', strip=True)
						#else:
						#    text_content = soup.get_text(separator=' ', strip=True)

						text_content = soup.get_text(separator=' ', strip=True)

						# On remplace le contenu par le texte nettoyé
						article_feed.content=text_content

						try:
							# Sauvegarder le contenu résumé dans le cache
							hash_key = hashlib.md5(article_feed.link.encode("utf-8")).hexdigest()
							cache_file_path = os.path.join(CACHE_DIR, f"{hash_key}.json")

							with open(cache_file_path, "w", encoding="utf-8") as jsonFile:
								json.dump(article_feed.model_dump(), jsonFile, indent=4, ensure_ascii=False)
						except Exception as e:
							print(f"Erreur lors de l'écriture  du fichier en cache {cache_file_path} : {e}")

						loop=loop+1

				except Exception as e:
					text_error=f"Erreur lors de la récupération via Selenium : {e}"
					print(text_error)
					pass
		except Exception as e:
			text_error=f"Erreur lors de la récupération via Selenium : {e}"
			print(text_error)
			text_content = text_error
			if (article_feed!= None):
				article_feed.content=text_content

		sizeOutput=len(articles_feed_instance.sources) if articles_feed_instance else 0
		if(sizeInput!=sizeOutput or sizeInput!=loop-1):
			print(f"Incohérence sur les valeurs de taille entre l'entrée et la sortie : {sizeInput} vs {sizeOutput} vs {loop}")

		convertToStr=articles_feed_instance.model_dump_json()    
		return convertToStr

		#return articles_feed

	@tool("summary_content_tool") 
	def summary_content_tool(articles_feed: ArticlesFeeds, local_model_name : str ="", local_model_max_token : int =5000, local_api_base: str="" ) -> str:
		"""
		articles_feed (ArticlesFeeds instance) is passed as input.
		Try to populate summary for each element in articles_feed source (list of ArticleFeed).

		"""
		articles_feed_instance = None
		try:
			articles_feed_instance = _coerce_articles_feeds(articles_feed)
		except Exception as e:
			print(f"Validation error: {e}")

		try:
			sizeInput=len(articles_feed_instance.sources) if articles_feed_instance else 0
			loop=1
			for i, article_feed in enumerate(articles_feed_instance.sources):
				try:

					# Si la taille d'origne est supérieur à 20 caractères et ne comporte pas de détection d'accès bloqué,
					# on résume le contenu sinon on le purge dans le flux sans modifier le cache

					if ( 
						(len(article_feed.content) >= 20) and \
						not("access denied" in article_feed.content.lower()) and \
						not("error" in article_feed.content.lower()) and \
						not("radware" in article_feed.content.lower()) and \
						not("captcha" in article_feed.content.lower()) \
						): 	
							summary = tools_litellm.litellm_summarize_text(article_feed.content, 
																			model_name=local_model_name, 
																			model_window_size=local_model_max_token,
																			base_url=local_api_base)

							# On affecte le résumé au contenu de l'article
							article_feed.content = summary

							# Vérifier si le cache existe pour cet article
							hash_key = hashlib.md5(article_feed.link.encode("utf-8")).hexdigest()
							cache_file_path = os.path.join(CACHE_DIR, f"{hash_key}-summary.json")

							# Si le cache existe, on sauvegarde le résumé
							if os.path.exists(cache_file_path):
								try:
									with open(cache_file_path, "w", encoding="utf-8") as jsonFile:
										json.dump(article_feed.model_dump(), jsonFile, indent=4, ensure_ascii=False)
								except Exception as e:
									print(f"Erreur lors de l'écriture  du fichier en cache {cache_file_path} : {e}")
					else:
						print(f"Pas de résumé, taille trop petite ou détection par robot")
					loop=loop+1

				except Exception as e:
					text_error=f"Erreur on summary generation : {e}"
					print(text_error)
					pass

		except Exception as e:
			text_error=f"Erreur on summary generation : {e}"
			print(text_error)
			text_content = text_error

			# On stocke le message d'erreur dans le contenu de l'article
			article_feed.content=text_content

		# Check de cohérence entrée/sortie
		sizeOutput=len(articles_feed_instance.sources) if articles_feed_instance else 0
		if(sizeInput!=sizeOutput or sizeInput!=loop-1):
			print(f"Incohérence sur les valeurs de taille entre l'entrée et la sortie : {sizeInput} vs {sizeOutput} vs {loop}")

		convertToStr=articles_feed_instance.model_dump_json()    
		return convertToStr

	@tool("get_articles_from_feeds_and_summarize")
	def get_articles_from_feeds_and_summarize(rss_feeds: str,  articles_by_feed: int = 3, number_of_articles_from_news_feed: int =15 , delta_days: int =3, local_model_name : str ="", local_model_max_token : int =5000, local_api_base: str="", cache_dir :str="", cache_hash_sent_dir :str="", cache_feeds_dir :str ="", cache_news_dir : str ="", cache_mastodon_dir: str ="", cache_classifier_dir :str ="" , blog_code: str= "", interactive_mode: bool =False ) -> str:
		"""
		Extract articles from RSS feeds provided in a comma-separated string.
		Parameters:
            - rss_feeds : list of feeds
            - articles_by_feed : number of articles to extract from feed
            - delta_days : only articles published in the last delta_days days are extracted
            - local_model_name : name of the local model to use for summarization
			- local_model_max_token : max token for the local model to use for summarization
			- local_api_base : base URL for the local API to use for summarization
			- cache_dir : directory to store the cache files
			- cache_hash_sent_dir : directory where are stored hash files already sent
			- cache_news_dir : directory where are stored news files
			- cache_mastodon_dir : directory where are stored mastodon files
			- cache_classifier_dir : : directory where are stored classifier files
			- cache_feeds_dir : directory where are stored feeds files
			- blog_code: code of the blog to use 
			- interactive_mode : to use interactive mode in url classifier
		Return ArticlesFeeds instance with the content populated.
		"""
		all_articles = ArticlesFeeds(title="", description="", sources=[])
		all_articles.sources = load_cache_articles(
											cache_feeds_dir, 
											cache_news_dir, 
											cache_mastodon_dir,											cache_classifier_dir,
											articles_by_feed=articles_by_feed, 
											number_of_articles_from_news_feed=number_of_articles_from_news_feed, 
											delta_days=delta_days, 
											blog_code=blog_code, 
											cache_hash_sent_dir=cache_hash_sent_dir,
											interactive_mode=interactive_mode
											)
		convertToStr=all_articles.model_dump_json()

		return convertToStr

	@tool("group_similar_articles_tool")
	def group_similar_articles_tool(articles_feed: ArticlesFeeds) -> str:
		"""
		Regroupe les articles sémantiquement similaires dans un objet ArticlesFeeds.
		Conserve le contenu le plus riche et ajoute un champ 'merged_sources' (liste de liens Markdown).
		"""
		start_time = time.time()
		
		_original_articles_feed = articles_feed  # garde la valeur brute avant coercition

		try:
			log_emoji("🔗", "Démarrage du regroupement d'articles similaires")

			articles_feed = _coerce_articles_feeds(articles_feed)

			similarity_threshold: float = 0.91
			log_emoji("📊", f"Seuil de similarité configuré: {similarity_threshold}")

			def get_embedding(text: str) -> np.ndarray:
				try:
					response = litellm.embedding(
						model="text-embedding-3-small",
						input=text
					)
					return np.array(response["data"][0]["embedding"])
				except Exception as e:
					log_emoji("❌", f"Erreur lors de la génération d'embedding: {e}")
					raise

			def cosine_sim(a: np.ndarray, b: np.ndarray) -> float:
				return np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b))

			articles = articles_feed.sources
			if not articles:
				log_emoji("⚠️", "Aucun article à traiter, retour du flux inchangé")
				return articles_feed.model_dump_json()

			log_emoji("📥", f"Traitement de {len(articles)} articles")

			# Générer des textes représentatifs pour l'analyse
			log_emoji("🔤", "Génération des textes représentatifs pour l'analyse")
			texts = [
				f"{a.title} {a.description or ''} {a.content or ''}".strip()
				for a in articles
			]
			
			log_emoji("🧠", f"Génération des embeddings pour {len(texts)} textes")
			embeddings = []
			failed_embeddings = 0
			batch_size = 5  # Traiter par lots pour optimiser
			
			for i in range(0, len(texts), batch_size):
				batch_texts = texts[i:i + batch_size]
				log_emoji("⚡", f"Traitement du lot {i//batch_size + 1}/{(len(texts) + batch_size - 1)//batch_size}")
				
				for j, text in enumerate(batch_texts):
					text_idx = i + j
					try:
						# Limiter la taille du texte pour optimiser les embeddings
						truncated_text = text[:8000] if len(text) > 8000 else text
						embedding = get_embedding(truncated_text)
						embeddings.append(embedding)
						
						if (text_idx + 1) % 10 == 0:  # Log tous les 10 embeddings
							log_emoji("📈", f"Embeddings générés: {text_idx + 1}/{len(texts)}")
					except Exception as e:
						log_emoji("❌", f"Erreur embedding article {text_idx}: {e}")
						failed_embeddings += 1
						# Utiliser un embedding zero en cas d'erreur
						embeddings.append(np.zeros(1536))
			
			if failed_embeddings > 0:
				log_emoji("⚠️", f"{failed_embeddings} embeddings ont échoué sur {len(texts)} total")

			visited = set()
			grouped_articles: List[ArticleFeed] = []
			groups_found = 0
			similar_pairs = 0
			similarity_matrix = {}

			log_emoji("🔍", "Analyse des similarités entre articles")
			
			# Pré-calcul de toutes les similarités pour optimiser
			total_comparisons = (len(articles) * (len(articles) - 1)) // 2
			log_emoji("📊", f"Calcul de {total_comparisons} comparaisons de similarité")
			
			comparisons_done = 0
			for i in range(len(articles)):
				for j in range(i + 1, len(articles)):
					try:
						sim = cosine_sim(embeddings[i], embeddings[j])
						similarity_matrix[(i, j)] = sim
						comparisons_done += 1
						
						if comparisons_done % 50 == 0:  # Log tous les 50 calculs
							log_emoji("🔢", f"Comparaisons: {comparisons_done}/{total_comparisons}")
							
						if sim >= similarity_threshold:
							similar_pairs += 1
							log_emoji("🔗", f"Articles similaires trouvés: '{articles[i].title[:40]}...' <-> '{articles[j].title[:40]}...' (sim: {sim:.3f})")
					except Exception as e:
						log_emoji("⚠️", f"Erreur calcul similarité {i}-{j}: {e}")
						similarity_matrix[(i, j)] = 0.0
			
			log_emoji("🎯", f"Matrice de similarité calculée: {similar_pairs} paires similaires détectées")
			
			# Algorithme de regroupement optimisé
			for i, article in enumerate(articles):
				if i in visited:
					continue

				group = [i]
				visited.add(i)
				
				# Utiliser la matrice pré-calculée pour le regroupement
				for j in range(i + 1, len(articles)):
					if j in visited:
						continue
					sim = similarity_matrix.get((i, j), 0.0)
					if sim >= similarity_threshold:
						group.append(j)
						visited.add(j)

				# Sélection intelligente du contenu principal
				# Critères : 1) longueur du contenu, 2) date de publication, 3) qualité du titre
				def score_article(idx):
					a = articles[idx]
					content_score = len(a.content or "") * 0.6
					title_score = len(a.title or "") * 0.3
					# Bonus pour les articles récents (si date disponible)
					date_score = 0.1 if a.publish_date else 0
					return content_score + title_score + date_score
				
				main_idx = max(group, key=score_article)
				main_article = articles[main_idx].model_copy()

				if len(group) > 1:
					groups_found += 1
					# Calculer la similarité moyenne du groupe
					group_similarities = []
					for idx1 in group:
						for idx2 in group:
							if idx1 < idx2:
								sim = similarity_matrix.get((idx1, idx2), 0.0)
								group_similarities.append(sim)
					
					avg_similarity = sum(group_similarities) / len(group_similarities) if group_similarities else 0.0
					log_emoji("📦", f"Groupe {groups_found}: fusion de {len(group)} articles (sim. moy: {avg_similarity:.3f})")
					log_emoji("🎪", f"   Article principal: '{main_article.title[:40]}...' (score: {score_article(main_idx):.0f})")

				# Générer la liste markdown des sources fusionnées avec plus d'infos
				merged_sources = []
				for idx in group:
					a = articles[idx]
					site = a.site_name or "Source inconnue"
					date = a.publish_date or "Date non définie"
					url = a.link or "#"
					# Ajouter un indicateur si c'est l'article principal
					prefix = "🎯 " if idx == main_idx else ""
					markdown_link = f"{prefix}[{site}, {date}]({url})"
					merged_sources.append(markdown_link)

				# Enrichir l'article avec des métadonnées de fusion
				main_article.merged_sources = merged_sources
				if len(group) > 1:
					main_article.fusion_metadata = FusionMetadata(
						merged_count=len(group),
						average_similarity=avg_similarity,
						fusion_timestamp=datetime.now().isoformat(),
						original_indices=group,
					)
				
				grouped_articles.append(main_article)

			# Statistiques finales avancées
			end_time = time.time()
			processing_time = end_time - start_time
			
			# Calcul des métriques avancées
			reduction_rate = ((len(articles) - len(grouped_articles)) / len(articles)) * 100 if articles else 0

			def _original_indices(article: ArticleFeed) -> list[int]:
				metadata = getattr(article, "fusion_metadata", None)
				if isinstance(metadata, FusionMetadata):
					return metadata.original_indices
				if isinstance(metadata, dict):
					return metadata.get("original_indices", [])
				return []

			avg_group_size = sum(len(_original_indices(article) or [0]) for article in grouped_articles) / len(grouped_articles) if grouped_articles else 0
			
			# Analyse de la distribution des tailles de groupes
			group_sizes = []
			for article in grouped_articles:
				metadata = getattr(article, "fusion_metadata", None)
				if isinstance(metadata, FusionMetadata) and metadata.merged_count:
					group_sizes.append(metadata.merged_count)
				elif isinstance(metadata, dict) and metadata.get("merged_count"):
					group_sizes.append(metadata["merged_count"])
				else:
					group_sizes.append(1)
			
			max_group_size = max(group_sizes) if group_sizes else 0
			single_articles = group_sizes.count(1)
			
			log_emoji("📊", f"=== RAPPORT DE REGROUPEMENT DÉTAILLÉ ===")
			log_emoji("⏱️", f"Temps de traitement: {processing_time:.2f}s")
			log_emoji("📈", f"Articles d'entrée: {len(articles)}")
			log_emoji("📉", f"Articles de sortie: {len(grouped_articles)}")
			log_emoji("🔗", f"Groupes créés: {groups_found}")
			log_emoji("🎯", f"Paires similaires détectées: {similar_pairs}")
			log_emoji("💾", f"Articles fusionnés: {len(articles) - len(grouped_articles)}")
			log_emoji("📊", f"Taux de réduction: {reduction_rate:.1f}%")
			log_emoji("📐", f"Taille moyenne des groupes: {avg_group_size:.1f}")
			log_emoji("🏆", f"Plus grand groupe: {max_group_size} articles")
			log_emoji("🎪", f"Articles non groupés: {single_articles}")
			
			if failed_embeddings > 0:
				log_emoji("⚠️", f"Échecs d'embeddings: {failed_embeddings}/{len(texts)}")
			
			# Performance metrics
			articles_per_second = len(articles) / processing_time if processing_time > 0 else 0
			log_emoji("⚡", f"Performance: {articles_per_second:.1f} articles/seconde")
			
			log_emoji("✅", "=== FIN DU RAPPORT DE REGROUPEMENT ===")

			# DEBUG: Vérifier les types de fusion_metadata avant le return
			log_emoji("🔍", f"DEBUG: Type de grouped_articles = {type(grouped_articles)}")
			for idx, article in enumerate(grouped_articles):
				meta_type = type(getattr(article, 'fusion_metadata', None))
				log_emoji("🔍", f"  Article {idx}: fusion_metadata type = {meta_type}")
				if hasattr(article, 'fusion_metadata') and article.fusion_metadata:
					meta_str = str(article.fusion_metadata)[:150]
					log_emoji("🔍", f"    Contenu: {meta_str}")

			return ArticlesFeeds(
				title=articles_feed.title,
				description=articles_feed.description,
				sources=grouped_articles
			).model_dump_json()

		except Exception as e:
			log_emoji("❌", f"Erreur critique dans group_similar_articles_tool: {e}")
			# Retourner le flux original si déjà coercé, sinon un objet vide sûr
			if isinstance(articles_feed, ArticlesFeeds):
				return articles_feed.model_dump_json()
			if isinstance(_original_articles_feed, ArticlesFeeds):
				return _original_articles_feed.model_dump_json()
			return ArticlesFeeds(title="", description="", sources=[]).model_dump_json()

	@tool("save_sent_hash_tool")
	def save_sent_hash_tool(cache_hash_sent_dir: str, articles_feed: ArticlesFeeds) -> str:
		"""
		Enregistre les empreintes (hashes) des articles déjà envoyés dans un fichier JSON
		pour éviter les doublons lors des prochains envois.

		Ce mécanisme permet de maintenir une base de données locale des articles déjà transmis,
		identifiés par leur hash unique. Cela garantit que chaque article n'est envoyé qu'une seule fois,
		même si le flux est rejoué plusieurs fois.

		Paramètres :
		----------
		cache_hash_sent_dir : str
			Le chemin du répertoire local dans lequel le fichier de cache JSON sera enregistré.
			Le fichier `sent_article_hashes.json` y sera créé ou mis à jour.

		articles_feed : ArticlesFeeds
			Un objet contenant les articles à enregistrer. Chaque article doit contenir un champ 'hash',
			utilisé comme identifiant unique.

		Retour :
		-------
		str
			Un message confirmant le nombre total de hash enregistrés dans la base, y compris les anciens.
		"""
		return _save_sent_hash_tool(cache_hash_sent_dir, articles_feed)

	@tool("inject_toc_tool")
	def inject_toc_tool(cache_generated_dir: str) -> str:
		"""
		Injecte une table des matières dans le fichier markdown brut dans le dossier cache_generated_dir.
		Écrit le fichier enrichi sous un nouveau nom.
		"""
		return _inject_toc_tool(cache_generated_dir)

	def validate_articlesfeeds_completeness(self, articles: ArticlesFeeds) -> str:
		report_lines = []
		incomplete_articles = []

		for article in articles.sources:
			missing_fields = []
			if not article.title.strip():
				missing_fields.append("title")
			if not article.link.strip():
				missing_fields.append("link")
			if not article.description.strip():
				missing_fields.append("description")
			if not article.publish_date.strip():
				missing_fields.append("publish_date")
			if not article.content.strip():
				missing_fields.append("content")
			if not article.site_name.strip():
				missing_fields.append("site_name")
			
			if missing_fields:
				incomplete_articles.append((article.title, missing_fields))

		if not incomplete_articles:
			return "✅ Tous les articles sont complets et prêts pour la mise en forme.\nNombre total d’articles : {}".format(len(articles.sources))
		
		report_lines.append("⚠️ Articles incomplets détectés :")
		for title, fields in incomplete_articles:
			report_lines.append(f"- {title or 'Titre manquant'} : champs manquants → {', '.join(fields)}")
		report_lines.append(f"\nArticles valides : {len(articles.sources) - len(incomplete_articles)} / {len(articles.sources)}")

		return "\n".join(report_lines)

	@crew
	def crew(self) -> Crew:
		"""Creates the LlmCrew crew"""

		return Crew(
			#agents=self.agents, # Automatically created by the @agent decorator
			#tasks=self.tasks, # Automatically created by the @task decorator

			agents= [
					self.news_researcher_all_in_one(),
					self.group_similar_content_technician(),
					#self.entity_enricher(),
					self.editor(),
					self.hash_registry_technician(),
					#self.precheck_agent(),
					#self.normalize_articles(),
					self.formatter(),
					self.markdown_technician(),
					self.emailer()
					],
			tasks= [
					self.extract_rss_task_all_in_one(),
					self.group_similar_content_task(),
					#self.enrich_article_entities_task(),
					self.select_articles_task(),
					self.save_sent_hash_task(),
					#self.precheck_task(),
					#self.normalize_articles_task(),
					self.format_task(),
					self.inject_toc_task(),
					self.email_task(),
			],

			# Task execution follows the predefined order in the task list, with the output of one task serving as context for the next.
			# The sequential process ensures tasks are executed one after the other, following a linear progression. This approach is ideal for projects requiring tasks to be completed in a specific order.
			process=Process.sequential,
			verbose=True,
			planning=True,
			planning_llm=self.my_llm,
			# Add site prefixe
			output_log_file = os.getenv('CREW_LOG','').replace("/", "/" + self.site.get("blog_code", "") + "_" )
			# process=Process.hierarchical, # In case you wanna use that instead https://docs.crewai.com/how-to/Hierarchical/
		)

