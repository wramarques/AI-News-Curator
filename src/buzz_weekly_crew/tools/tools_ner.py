# pip install termcolor

from collections import namedtuple
import re

#For color print
from termcolor import colored
from bs4 import BeautifulSoup
from langchain_text_splitters import CharacterTextSplitter
import json
from collections import defaultdict
import numpy as np

# Import du système de logging unifié
try:
    from tools.unified_logging import log_emoji, log_section_start, log_section_end
except ImportError:
    # Fallback si l'import échoue
    def log_emoji(emoji, message):
        print(f"{emoji} {message}")
    def log_section_start(emoji, title, section_id):
        print(f"{emoji} {title}")
    def log_section_end(section_id):
        pass

def clean_content(text):
    cleaned_text = text.replace('\xa0', ' ')  # Replace non-breaking space with a regular space
    cleaned_text = cleaned_text.replace('…', '... ')  # Replace non-breaking space with a regular space
    
    return cleaned_text

def remove_non_text_characters(text):
    # Regex pattern to match all non-text characters except punctuation
    pattern = re.compile(r'[^\w\s.,!?;:\'\"()\[\]{}-]')
    # Substituting all non-text characters with an empty string
    cleaned_text = pattern.sub('', text)
    return cleaned_text

def remove_html_tags(input):
    soup = BeautifulSoup(input, 'html.parser')
    return soup.get_text()

def get_langchain_chunk_list_from_text(txt, tokenizer, model, ner_pipeline):
    try:
    # Get size model to define chunk size  == 1024 for Bart / == 512 for Bert
        overlap_size=50

        if(tokenizer==None):
            log_emoji("❌", "Erreur, le tokenizer n'est pas instancié") 

        if (hasattr(tokenizer, 'model_max_length')):
            window_size= tokenizer.model_max_length
        else:
            # Model fintune de roberta qui hérite du window size
            if (hasattr(tokenizer, 'model_max_length')):
                if ( tokenizer.name_or_path=="FacebookAI/xlm-roberta-large-finetuned-conll03-english") :
                    window_size=512 
            else:
                log_emoji("❌", "Erreur avec le tokenizer pas de propriété") 
        # remove_non_breaking_spaces pour nettoyer le texte des caractères non désirés.
        txt = clean_content(txt)

        text_splitter = CharacterTextSplitter(
            separator=" ",
            chunk_size=window_size,
            chunk_overlap=overlap_size,
            length_function=len
        )

        chunks = text_splitter.split_text(txt)
        return chunks
    except Exception as e:
        print (f"❌ Erreur dans get_langchain_chunk_list_from_text : {e}") 
        return []

def deduplicate_entities_by_word_group(entities: list):
    seen = set()
    unique = []
    for ent in entities:
        key = (ent["word"], ent["entity_group"])
        if key not in seen:
            seen.add(key)
            unique.append(ent)
    return unique

def filter_entities_by_group_percentile(
    entities: list,
    score_threshold: float = 0.97,
    percentile_threshold: float = 97
) -> list:
    if not entities:
        return []

    # Grouper par entity_group d'abord
    groups = defaultdict(list)
    for ent in entities:
        groups[ent["entity_group"]].append(ent)

    final_filtered = []

    for group_name, group_entities in groups.items():
        # Grouper par word dans ce groupe
        word_buckets = defaultdict(list)
        for ent in group_entities:
            word_buckets[ent["word"]].append(ent)

        # Calculer stats pour chaque mot
        stats = []
        for word, group in word_buckets.items():
            scores = [float(e["score"]) for e in group]
            stats.append({
                "word": word,
                "mentions": len(group),
                "mean_score": float(np.mean(scores))
            })

        if not stats:
            continue

        # Calculer seuil de fréquence (percentile) dans ce groupe
        mention_counts = [s["mentions"] for s in stats]
        percentile_cutoff = np.percentile(mention_counts, percentile_threshold)

        # Identifier les mots à garder pour ce groupe
        valid_words = {
            s["word"] for s in stats
            if s["mentions"] >= percentile_cutoff and s["mean_score"] >= score_threshold
        }

        # Filtrer les entités du groupe
        final_filtered.extend([
            ent for ent in group_entities
            if ent["word"] in valid_words
        ])

    return final_filtered

def get_ner_json_result(txt, tokenizer, model, ner_pipeline, min_score_threshold=0.990, extraDebug=False):
    '''
    Chunk entry text with corresponding model windows size in token. 
    Each chunk is passed in NER pipeline and a global json is returned
    '''
    # chunks_lst = get_chunk_list_from_text(txt, tokenizer, model, ner_pipeline)
    # Chunk with LangChain
    chunks_lst = get_langchain_chunk_list_from_text(txt, tokenizer, model, ner_pipeline)
    results_json = []

    try:
        index=1
        for chunk in chunks_lst:
            ner_json=ner_pipeline(chunk)
            if (extraDebug):
                print(f"\t\t\t Chunk → {chunk}  ")
                print(f"###################### ")

            # Apply Threshold score
            if (extraDebug):
                for ner_elmt in ner_json:
                    print(f"\t\t\t Before filter → {ner_elmt['word']} // Group: {ner_elmt['entity_group']} // Score: {ner_elmt['score']}  ")                        

            ner_json = [entity for entity in ner_json if entity['score'] > min_score_threshold]

            print(f"\t\t----------------")
            print(f"\t\t{index} / {len(chunks_lst)} → Apply NER detection on this chunk → Add {len(ner_json)} NER - Total: {len(results_json)}")
    
            for ner_elmt in ner_json:
                if ner_elmt not in results_json:
                    results_json.append(ner_elmt)
                    print(f"\t\t\t Add → {ner_elmt['word']} // Group: {ner_elmt['entity_group']} // Score: {ner_elmt['score']}")
                else:
                    print(f"\t\t\t ⏩ Déjà présent → {ner_elmt['word']}")

            index=index+1

        print(colored(f"\t\t- --------------- ","light_cyan"))
        print(colored(f"\t\t- NER before filtering : {results_json} ","light_cyan"))
        print(colored(f"\t\t- Total NER before filtering : {len(results_json)} NER ","light_cyan"))

        results_json= filter_entities_by_group_percentile(
            entities=results_json, 
            score_threshold=min_score_threshold,
            percentile_threshold=97  # e.g. 97e percentile
            )   

        print(colored(f"\t\t- --------------- ","light_cyan"))
        print(colored(f"\t\t- NER after filtering : {results_json} ","light_cyan"))
        print(colored(f"\t\t- Total NER after group by percentile : {len(results_json)} NER ","light_cyan"))

        results_json= deduplicate_entities_by_word_group(results_json)

        print(colored(f"\t\t- --------------- ","light_cyan"))
        print(colored(f"\t\t- NER after filtering : {results_json} ","light_cyan"))
        print(colored(f"\t\t- Total NER after word grouping : {len(results_json)} NER ","light_cyan"))

        print(colored(f"\t\t- --------------- ","light_cyan"))
        print(colored(f"\t\t- General total for article : {len(results_json)} NER ","light_cyan"))
        print(colored(f"\t\t- --------------- ","light_cyan"))

        return results_json
    except Exception as e:
        print (f"❌ Erreur dans get_ner_json_resut : {e}") 
        return results_json

def get_ner_tokenizer_model_pipeline():

    ##### Define Model and tokenizer
    # Import torch
    # OpenAI class as MISC on art-478692 
    #from transformers import AutoTokenizer,  AutoModelForTokenClassification
    #tokenizer = AutoTokenizer.from_pretrained("Jean-Baptiste/camembert-ner")
    #model = AutoModelForTokenClassification.from_pretrained("Jean-Baptiste/camembert-ner")

    #  FaceBoook MultiLanguage 
    # Work better on ORG detection. Ex: OpenAI is detected as ORG and as MISC by camembert-ner in some context.
    # It could provide some missvalues but doesn't matter they will be filtered by XML génération and to Keep Files
    # https://huggingface.co/FacebookAI/xlm-roberta-large-finetuned-conll03-english

    try:    
        from transformers import AutoTokenizer, AutoModelForTokenClassification
        tokenizer = AutoTokenizer.from_pretrained("FacebookAI/xlm-roberta-large-finetuned-conll03-english")
        model = AutoModelForTokenClassification.from_pretrained(
            "FacebookAI/xlm-roberta-large-finetuned-conll03-english",
            low_cpu_mem_usage=False)  # désactive lazy loading qui peut causer des erreurs Cannot copy out of meta tensor; no data!

        # Credit Mutuel Arkea based on Jean-Baptiste/camembert-ner with inference time divides by two
        # https://huggingface.co/cmarkea/distilcamembert-base-ner
        # Same issue as Jean-Baptiste/camembert-ner OpenAI class as MISC on art-478692 
        #from transformers import AutoTokenizer, AutoModelForTokenClassification
        #tokenizer = AutoTokenizer.from_pretrained("cmarkea/distilcamembert-base-ner")
        #model = AutoModelForTokenClassification.from_pretrained("cmarkea/distilcamembert-base-ner")

        ##### Define NER Pipeline
        from transformers import pipeline
        ner_pipeline  = pipeline('ner', model=model, tokenizer=tokenizer, aggregation_strategy="simple")

        return tokenizer, model, ner_pipeline
    except Exception as e:
        print(f"❌ Erreur lors de 'exécution de get_ner_tokenizer_model_pipeline : {e}")
        return None, None, None

def jsonToObjectDecoder(jsonDict):
    return namedtuple('X', jsonDict.keys())(*jsonDict.values())

def getNERFromContent(articleFeed, tokenizer, model, ner_pipeline, min_score_threshold=0.99):
    try:
        ner_hf_json_object=get_ner_json_result(articleFeed.content, tokenizer, model, ner_pipeline, min_score_threshold=0.99)
        return ner_hf_json_object
    except Exception as e:
        print(f"Erreur sur getNERFromContent : {e}")
