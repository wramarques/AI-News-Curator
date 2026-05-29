import os
from crewai import Agent, Crew, Process, Task, LLM
from crewai.tasks.output_format import OutputFormat
from crewai.project import CrewBase, agent, crew, task
from crewai.tools import tool
from crewai_tools import DallETool

#from langchain_groq import ChatGroq
from buzz_weekly_crew.tools.social_tools import SocialTools
from buzz_weekly_crew.tools.browser_tools import BrowserTools
from buzz_weekly_crew.tools.gmail_tools import GmailTools

from buzz_weekly_crew.tools import tools_litellm

from buzz_weekly_crew.models import Report
from buzz_weekly_crew.models import ArticlesFeeds
from buzz_weekly_crew.models import ArticleFeed

from bs4 import BeautifulSoup
import hashlib

from tqdm import tqdm
from urllib.parse import urlparse

import json

# Import des outils de debug
from tools.tools_summarize import clean_article_data_for_llm

# Définir le répertoire de cache global
CACHE_DIR = "cache"
os.makedirs(CACHE_DIR, exist_ok=True)

from selenium import webdriver
from selenium.webdriver.chrome.service import Service as ChromeService
from webdriver_manager.chrome import ChromeDriverManager
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

# Configuration optimisée pour le scraping
chrome_options = Options()

# Mode headless (sans interface graphique)
#chrome_options.add_argument("--headless=new")

# Désactiver JavaScript si non nécessaire
chrome_options.add_experimental_option("prefs", {  "profile.default_content_setting_values.javascript": 2})

# Désactiver les images pour accélérer le chargement
chrome_options.add_experimental_option("prefs", { "profile.managed_default_content_settings.images": 2})

# Désactiver les notifications
chrome_options.add_argument("--disable-notifications")

# Désactiver le GPU pour réduire la consommation de ressources
chrome_options.add_argument("--disable-gpu")

# Désactiver les extensions
chrome_options.add_argument("--disable-extensions")

# Désactiver divers services en arrière-plan
chrome_options.add_argument("--disable-background-networking")
chrome_options.add_argument("--disable-background-timer-throttling")
chrome_options.add_argument("--disable-breakpad")
chrome_options.add_argument("--disable-client-side-phishing-detection")
chrome_options.add_argument("--disable-default-apps")

# User-agent (optionnel, selon vos besoins)
chrome_options.add_argument("user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

# Désactiver la sandbox pour plus de performance (attention à la sécurité)
chrome_options.add_argument("--no-sandbox")

# Initialisation du navigateur
service = ChromeService(ChromeDriverManager().install())
browser = webdriver.Chrome(service=service, options=chrome_options)


# Use a constant for the LLM configuration
#LLM = ChatGroq(
#	model=f"groq/{os.getenv('GROQ_MODEL_NAME', 'llama3-70b-8192')}",
#	temperature=1.5, 
#	groq_api_key=os.getenv('GROQ_API_KEY')
#)
#USE_OPENAI = os.getenv('USE_OPENAI', False)

# Use a constant for the DALL-E tool configuration
# DALLE_TOOL = DallETool(model="dall-e-3", size="1792x1024", quality="hd", n=1)

from pydantic import BaseModel
class BuzzWeeklyCrewState(BaseModel):
    user_input: str = ""
    crewai_output: str = ""
    token_usage: str = ""

from crewai.flow.flow import Flow, listen, start
@CrewBase
class BuzzWeeklyCrew(Flow[BuzzWeeklyCrewState]):
	"""LlmCrew crew"""

	def report_to_markdown(data: dict) -> str:
		report = Report.model_validate(data)
		markdow=report.to_markdown()
		return markdow

	def __init__(self, MODEL, API_BASE):
		# Même avec Ollama il faut passer un API_KEY vide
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
# Researcher agent and task
# -----------------------------------
	@agent
	def news_researcher(self) -> Agent:
		# Récupérer l'objet outil
		tool = self.get_articles_from_feeds
		# Configurer l'attribut result_as_answer directement sur l'objet
		tool.result_as_answer = True		
	
		return Agent(
			config=self.agents_config["news_researcher"],
			verbose=True,
			tools=[tool],
			#In sequential processes, if an agent has allow_delegation set to True, they can delegate tasks to other agents in the crew. 
			# This feature is automatically set up when there are multiple agents in the crew.
			allow_delegation=False
		)

	@task
	def extract_rss_task(self) -> Task:
		return Task(
			config=self.tasks_config['extract_rss_task'],
			agent=self.news_researcher(), 			
			output_pydantic=ArticlesFeeds,
			#output_format=OutputFormat.RAW,			
			output_file='generated/1_extracted_rss.json',
			callback=lambda output: self._validate_output_extract(output, None),
			verbose=True,
			max_retries=1,			
		)		
# -----------------------------------
# Content extractor agent and task
# -----------------------------------
	@agent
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
			max_iter=1,
		)

	@task
	def extract_content_task(self) -> Task:
		return Task(
			config=self.tasks_config['extract_content_task'],
			agent=self.content_extractor(), 			
			output_pydantic=ArticlesFeeds,
			output_file='generated/2_extracted_content.json',
			#context=[self.extract_rss_task()],
			callback=lambda output: self._validate_output_extract(output, self.extract_rss_task()),
		)

# -----------------------------------
# Web content scrapper agent and task
# -----------------------------------
	@agent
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
			max_iter=1,
	)

	@task
	def web_content_scrapper_task(self) -> Task:
		return Task(
			config=self.tasks_config['web_content_scrapper_task'],
			agent=self.web_content_scrapper(),  			
			output_pydantic=ArticlesFeeds,
			output_file='generated/3_extracted_selenium_content.json',
			#context=[self.extract_rss_task(),self.extract_content_task()],
			callback=lambda output: self._validate_output_extract(output, self.extract_content_task()),			
		)

# -----------------------------------
# Summary content agent and task
# -----------------------------------
	@agent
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
			max_iter=1,
	)

	@task
	def summary_content_task(self) -> Task:
		return Task(
			config=self.tasks_config['summary_content_task'],
			agent=self.summary_content(),  			
			output_pydantic=ArticlesFeeds,
			output_file='generated/4_extracted_summary_content.json',
			#context=[self.extract_rss_task(),self.extract_content_task(),self.web_content_scrapper_task()],
			callback=lambda output: self._validate_output_extract(output, self.web_content_scrapper_task())
		)

# -----------------------------------
# Editor agent and task
# -----------------------------------
	@agent
	def editor(self) -> Agent:
		return Agent(
			config=self.agents_config["editor"],
			verbose=True,
			output_json=ArticlesFeeds,
			max_iter=1,
		)

	@task
	def select_articles_task(self) -> Task:
		return Task(
			config=self.tasks_config['select_articles_task'],
			agent=self.editor(), 		
			output_pydantic=ArticlesFeeds,
			output_file='generated/5_selected_articles.json',
			#context=[self.extract_rss_task(),self.extract_content_task(),self.web_content_scrapper_task(),self.summary_content_task()],			
			callback=lambda output: self._validate_output_extract(output, self.summary_content_task())
		)

# -----------------------------------
# Formatter agent and task	
# -----------------------------------
	@agent
	def formatter(self) -> Agent:
		return Agent(
			config=self.agents_config["formatter"],
			verbose=True,
			#output_json=ArticlesFeeds,
			max_iter=1,
		)

	@task
	def format_task(self) -> Task:
		return Task(
			config=self.tasks_config['format_task'],
			agent=self.formatter(), 			
			#output_pydantic=Report,
			expected_output="A markdown file",
			output_file='generated/6_final_result.md',
			#context=[self.extract_rss_task(),self.extract_content_task(),self.web_content_scrapper_task(),self.summary_content_task(),self.select_articles_task()],			
			callback=lambda output: self._validate_output_extract(output, self.select_articles_task())
		)
# -----------------------------------
# Email agent and task
# -----------------------------------
	@agent
	def emailer(self) -> Agent:

		return Agent(
			config=self.agents_config["emailer"],
			verbose=True,
			#output_json=ArticlesFeeds,
			max_iter=1,
		)

	@task
	def email_task(self) -> Task:

		# Récupérer l'objet outil
		tool =  GmailTools.send_markdown_email_via_gmail
		# Configurer l'attribut result_as_answer directement sur l'objet
		tool.result_as_answer = True		

		return Task(
			config=self.tasks_config['email_task'],
			agent=self.emailer(), 	
			tools=[tool],		
			#output_pydantic=Report,
			#expected_output="A markdown file",
			output_file='generated/7_gmail_sent.json',
			#context=[self.extract_rss_task(),self.extract_content_task(),self.web_content_scrapper_task(),self.summary_content_task(),self.select_articles_task(),self.format_task()],			
			callback=lambda output: self._validate_output_extract(output, self.format_task())
		)

	"""
	"""
	@crew
	def crew(self) -> Crew:
		"""Creates the LlmCrew crew"""

		return Crew(
			agents=self.agents, # Automatically created by the @agent decorator
 			#tasks=[
			#	 self.extract_rss_task(),
	        #     self.extract_content_task(),
			#	 self.web_content_scrapper_task(),				 
			#	 self.summary_content_task(),
			#	 self.select_articles_task(),
			#	 self.format_task(),
			#	 self.email_task(),
			#],
			tasks=self.tasks, # Automatically created by the @task decorator
			# Task execution follows the predefined order in the task list, with the output of one task serving as context for the next.
			# The sequential process ensures tasks are executed one after the other, following a linear progression. This approach is ideal for projects requiring tasks to be completed in a specific order.
			process=Process.sequential,
			verbose=True,
			planning=True,
			planning_llm=self.my_llm,
			# process=Process.hierarchical, # In case you wanna use that instead https://docs.crewai.com/how-to/Hierarchical/
		)

	def _validate_output_extract(self, output, previous_task):
		input_data = previous_task.output.raw if previous_task else None
		output_data = output.raw if output else None
		
		try :
			if input_data!=None:
				jsonObj_input = json.loads(input_data)
				if jsonObj_input!=None:
					inputObj = ArticlesFeeds.model_validate(jsonObj_input)

			if output_data!=None:
				jsonObj_output = json.loads(output_data)
				if jsonObj_output!=None:
					outputObj = ArticlesFeeds.model_validate(jsonObj_output)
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

		try:
			for feed in rss_feeds:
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
										# Nettoyer les données pour alléger le contexte LLM
										jsonObj = clean_article_data_for_llm(jsonObj)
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
								site_name=BrowserTools.extraire_nom_site(elementFeed.link),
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

		#return all_articles
		 
		convertToStr=all_articles.model_dump_json()    
		return convertToStr

	@tool("get_content_from_article") 
	def get_content_from_article(articles_feed: ArticlesFeeds, activate_crawl_content: bool = False ) -> str:
		"""
		ArticlesFeeds instance is passed as input.
		Try to populate the content member for each element in ArticleFeed array.
		Return the ArticlesFeeds instance with the content populated.
		After first try, if the content is still empty, don't retry.
		"""
		articles_feed_instance = None
		from pydantic import ValidationError
		try:
			# Validate input using Pydantic
			articles_feed_instance = ArticlesFeeds.model_validate(articles_feed)
		except ValidationError as e:
			print(f"Validation error: {e}")
			pass

		try:
			# Si article_feed est un dict, le convertir en instance ArticleFeed
			if isinstance(articles_feed_instance, dict):
				articles_feed_instance = ArticlesFeeds.model_validate(articles_feed_instance)

			for i, article_feed in enumerate(articles_feed_instance.sources):

				# Vérifier si le cache existe pour cet article
				hash_key = hashlib.md5(article_feed.link.encode("utf-8")).hexdigest()
				cache_file_path = os.path.join(CACHE_DIR, f"{hash_key}.json")

				# Si le cache existe, on le charge
				if os.path.exists(cache_file_path):
					with open(cache_file_path, "r", encoding="utf-8") as jsonFile:
						jsonObj = json.load(jsonFile)
						if jsonObj!=None:
							# Nettoyer les données pour alléger le contexte LLM
							jsonObj = clean_article_data_for_llm(jsonObj)
							article_feed = ArticleFeed.model_validate(jsonObj)
							articles_feed_instance.sources[i] = article_feed

				if (activate_crawl_content and (len(article_feed.content)) == 0):

					content=BrowserTools.read_website(article_feed.link)
					if  not ("access denied" in content.lower() or "error" in content.lower()):
					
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
		except Exception as e:
			print (f"Erreur lors de la récupération du contenu de l'article.")

		#return articles_feed
		convertToStr=articles_feed_instance.model_dump_json()    
		return convertToStr

	@tool("get_content_from_selenium") 
	def get_content_from_selenium(articles_feed: ArticlesFeeds ) -> str:
		"""
		ArticlesFeeds instance is passed as input.
		Try to populate the content member for each element in ArticleFeed array by scrapping url with Selenium.
		Return the ArticlesFeeds instance with the content populated.
		After first try, if the content is still empty, don't retry.
		"""
		text_content=""

		articles_feed_instance = None
		from pydantic import ValidationError
		try:
			# Validate input using Pydantic
			articles_feed_instance = ArticlesFeeds.model_validate(articles_feed)
		except ValidationError as e:
			print(f"Validation error: {e}")
			pass

		try:
			# Si article_feed est un dict, le convertir en instance ArticleFeed
			if isinstance(articles_feed_instance, dict):
				articles_feed_instance = ArticlesFeeds.model_validate(articles_feed_instance)

			for i, article_feed in enumerate(articles_feed_instance.sources):

				browser.get(article_feed.link)

				# Attendre jusqu'à ce qu'un élément spécifique soit présent
				#element = WebDriverWait(browser, 10).until(
				#    EC.presence_of_element_located((By.ID, "body"))
				#)

				WebDriverWait(browser, 30).until(
					lambda d: d.execute_script('return document.readyState') == 'complete'
				)

				html_source = browser.page_source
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

				if( len(article_feed.content) <= 20):
					article_feed.content=text_content

					try:
						# Sauvegarder le contenu résumé dans le cache
						hash_key = hashlib.md5(article_feed.link.encode("utf-8")).hexdigest()
						cache_file_path = os.path.join(CACHE_DIR, f"{hash_key}.json")

						with open(cache_file_path, "w", encoding="utf-8") as jsonFile:
							json.dump(article_feed.model_dump(), jsonFile, indent=4, ensure_ascii=False)
					except Exception as e:
						print(f"Erreur lors de l'écriture  du fichier en cache {cache_file_path} : {e}")

		except Exception as e:
			text_error=f"Erreur lors de la récupération via Selenium : {e}"
			print(text_error)
			text_content = text_error
			if (article_feed!= None):
				article_feed.content=text_content

		convertToStr=articles_feed_instance.model_dump_json()    
		return convertToStr

		#return articles_feed

	@tool("summary_content_tool") 
	def summary_content_tool(articles_feed: ArticlesFeeds, local_model_name : str ="", local_model_max_token : int =5000, local_api_base: str="" ) -> str:
		"""
		Set summary for each article content in articles_feed (ArticlesFeeds instance).
		"""
		try:
			# Si article_feed est un dict, le convertir en instance ArticleFeed
			if isinstance(articles_feed, dict):
				articles_feed = ArticlesFeeds.model_validate(articles_feed)

			for i, article_feed in enumerate(articles_feed.sources):

				# Vérifier si le cache existe pour cet article
				hash_key = hashlib.md5(article_feed.link.encode("utf-8")).hexdigest()
				cache_file_path = os.path.join(CACHE_DIR, f"{hash_key}-summary.json")

				# Si le cache existe, on le charge
				if os.path.exists(cache_file_path):
					with open(cache_file_path, "r", encoding="utf-8") as jsonFile:
						jsonObj = json.load(jsonFile)
						if jsonObj!=None:
							# Nettoyer les données pour alléger le contexte LLM
							jsonObj = clean_article_data_for_llm(jsonObj)
							article_feed = ArticleFeed.model_validate(jsonObj)

							summary = tools_litellm.litellm_summarize_text(article_feed.content, 
																			model_name=local_model_name, 
																			model_window_size=local_model_max_token,
																			base_url=local_api_base)
							# Conserver le résumé dans le cache
							article_feed.content = summary

		except Exception as e:
			text_error=f"Erreur on summary generation : {e}"
			print(text_error)
			text_content = text_error

			article_feed.content=text_content

		convertToStr=articles_feed.model_dump_json()    
		return convertToStr

	@tool
	def get_articles_from_feeds_and_summarize(rss_feeds_str: str, activate_crawl_content: bool = False,  take: int = 3, delta_days: int =3, local_model_name : str ="", local_model_max_token : int =5000, local_api_base: str="" ) -> str:
		"""
		Returns content from articles in list of feeds provided in a comma-separated string.
		"""
		rss_feeds = [feed.strip() for feed in rss_feeds_str.strip().split(',')]
		all_articles = []

		try:
			for feed in rss_feeds:
				articles = BrowserTools.get_article_links(feed, take)
				for article in tqdm(articles, desc=f"Loading article for feed {feed[:take]}"):
					# Compute unique hash based on link
					hash_key = hashlib.md5(article.link.encode("utf-8")).hexdigest()
					cache_file_path = os.path.join(CACHE_DIR, f"{hash_key}.json")

					dateContent=article.pubDate if 'pubDate' in article else article.published if 'published' in article else article.updated 

					if(BrowserTools.date_diff_exceeds_rss(dateContent,delta_days)):

						article_json= None
						# Vérifier si le cache existe pour cet article
						try:
							if os.path.exists(cache_file_path):
								with open(cache_file_path, "r", encoding="utf-8") as jsonFile:
									article_json = json.load(jsonFile)
						except Exception as e:
							print(f"Erreur lors de la lecture du fichier cache {cache_file_path} : {e}")

						if article_json==None:
							# Extracting the required fields
							title = article.title
							link = article.link
							description = article.description
							pub_date = article.pubDate if 'pubDate' in article else article.updated

							content=""
							summary=""
							if activate_crawl_content:
								content=BrowserTools.read_website(link)
								if ("access denied" in content.lower() or "trafic" in content.lower()):
									print(f"Détection d'accès au contenu bloqué : {link}")
								else:
									summary = tools_litellm.litellm_summarize_text(content, 
																				model_name=local_model_name, 
																				model_window_size=local_model_max_token,
																				base_url=local_api_base)

							# Converting the article to a JSON string
							data = {
								'title': title,
								'link': link,
								'description': description,
								'publish_date': pub_date,
								'content': summary
							}

							article_json = json.dumps(data, indent=4)

							# Sauvegarder le résultat de la traduction dans le cache
							with open(cache_file_path, "w", encoding="utf-8") as jsonFile:
								json.dump(data, jsonFile, indent=4, ensure_ascii=False)
						
						# Adding the JSON string to the final list
						all_articles.append(article_json)

		except Exception as e:
			print(f"Erreur : {e}")

		return json.dumps(all_articles, indent=2)        		