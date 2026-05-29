from pydantic import BaseModel, ConfigDict, Field, field_validator
from typing import List, Dict, Optional
from datetime import datetime
import json

class FusionMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid")
    merged_count: Optional[int] = Field(default=None, description="Nombre d'articles fusionnés")
    average_similarity: Optional[float] = Field(default=None, description="Similarité moyenne entre les articles fusionnés")
    fusion_timestamp: Optional[str] = Field(default=None, description="Timestamp de la fusion")
    original_indices: List[int] = Field(default_factory=list, description="Indices des articles d'origine dans le groupe fusionné")


class ArticleFeed(BaseModel):
    title: str = Field(description="Title article")
    link: str = Field(description="Link article")
    description: str = Field(description="Article description")    
    publish_date: str = Field(description="Article publication date")   
    content: str = Field(description="Article main content")         
    hash: Optional[str] = Field(default="", description="Hash for caching purposes")
    site_name: Optional[str] = Field(default="", description="Article site name, source of the article")
    persons: Optional[List[str]] = Field(default_factory=list, description="List of persons mentioned in the article") 
    companies: Optional[List[str]] = Field(default_factory=list, description="List of companies mentioned in the article")
    topics: Optional[List[str]] = Field(default_factory=list, description="List of topics mentioned in the article")
    source_name: Optional[str] = Field(default="", description="Article source name (from RSS feed or news search)")    
    source_query: Optional[str] = Field(default="", description="Query used or feed origin for content")
    accept: Optional[str] = Field(default="", description="JWT for accept link")
    reject: Optional[str] = Field(default="", description="Jwt for reject link")

     # ✅ Nouveau champ optionnel
    merged_sources: Optional[List[str]] = Field(
        default=None,
        description="Liste des sources d’origine fusionnées, au format [Nom, Date](URL)"
    )
    fusion_metadata: Optional[FusionMetadata] = Field(
        default=None,
        description="Métadonnées de fusion (merged_count, average_similarity, fusion_timestamp)"
    )
    raw_content: Optional[str] = Field(
        default=None,
        description="Pour le debug, source du contenu de l'article"
    )
    
    @field_validator('fusion_metadata', mode='before')
    @classmethod
    def validate_fusion_metadata(cls, v):
        """Convertir fusion_metadata si elle arrive en tant que str ou dict mal formé"""
        if v is None:
            return None
        
        # Si c'est déjà un objet FusionMetadata, retourner tel quel
        if isinstance(v, FusionMetadata):
            return v
        
        # Si c'est un dict, le convertir en FusionMetadata
        if isinstance(v, dict):
            return FusionMetadata(**v)
        
        # Si c'est une string, essayer de la parser en JSON
        if isinstance(v, str):
            try:
                # Essayer d'abord avec json.loads (guillemets doubles)
                data = json.loads(v)
                return FusionMetadata(**data)
            except json.JSONDecodeError:
                # Si ça échoue, essayer de remplacer les apostrophes par des guillemets
                try:
                    v_fixed = v.replace("'", '"')
                    data = json.loads(v_fixed)
                    return FusionMetadata(**data)
                except (json.JSONDecodeError, TypeError):
                    # Si tout échoue, retourner None
                    print(f"⚠️ Impossible de parser fusion_metadata: {v[:100]}")
                    return None
        
        return v
    
class ArticlesFeeds(BaseModel):
    title: str = Field(description="Global title")
    description: str = Field(description="Global  description")    
    sources: List[ArticleFeed] = Field(
        default_factory=list,
        description="List of articles in feeds"
    )

class FeedbackToken(BaseModel):
    uid: str
    add_or_exclude: str
    #article: ArticleFeed
    link: str
    source_name: str 
    source_query: str
    hash :str
    cache_classifier_dir :str
    cache_article_item_dir :str
    exp: datetime

# ##################
# Report de prod
# ##################
class ReportSection(BaseModel):
    section_emoji: str = Field(description="Section emoji (e.g., 🔍, 📊, 🎯, 📅, 📌, ➡️)")
    section_title: str = Field(description="Section title in markdown format ## Titre de section with 🔍 icon as anchor")
    section_description: str = Field(description="Section description")
    section_content: str = Field(description="Main content of the section")
    #section_source: str = Field(description="Link to the article source with url as anchor")

    key_insights: List[str] = Field(description="Key insights from this section in French")

    recommendations: List[str] = Field(
        default_factory=list,
        description="Optional recommendations based on findings in French"
    )
   
    ner: List[str] = Field(
        default_factory=list,
        description="Optional named entities detected (person, companies, topics) "
    )

    #sources: List[Dict[str, str]] = Field(
    #    description="Sources with title and URL used in this section",
    #    default_factory=list
    #)

class Report(BaseModel):
    report_title: str = Field(description="Un titre général du rapport en Français")
    generation_date: str = Field(description="Date de génération du rapport au format DD-MM-YYYY")
    executive_summary: str = Field(description="Un résumé global du contenu de chacune des section en Français")

    table_of_contents: List[Dict[str, str]] = Field(
        description="Un sommaire (table of content) avec des liens au format markdown qui pointent vers chaque intitulé de section (header). Former les ancre en convertissant le text en minuscule sans espaces et en replacant ces caracatères par des tirets (-)).",
        default_factory=list
    )

    key_findings: List[Dict[str, str]] = Field(
        description="Liste de point d'intérêt",
        default_factory=list
    )

    report_sections: List[ReportSection] = Field(
        description="Une liste des différentes sections"
    )

    #next_steps: List[str] = Field(description="Recommended next steps")
    
    sources: List[ArticleFeed] = Field(
        description="Toutes les sources utilisées dans le rapport",
        default_factory=list
    )

# ##################
# Report de test    
# ##################
class Test_ReportSection(BaseModel):
    section_emoji: str = Field(description="Section emoji (e.g., 🔍, 📊, 🎯, 📅, 📌, ➡️)")
    section_title: str = Field(description="Section title")
    section_description: str = Field(description="Section description")
    section_content: str = Field(description="Main content of the section")
    section_source: str = Field(description="Link to the article source")

class Test_Report(BaseModel):
    report_title: str = Field(description="Title of the report in French")
    generation_date: str = Field(description="Report generation date")
    executive_summary: str = Field(description="A concise executive summary in French")

    table_of_contents: List[Dict[str, str]] = Field(
        description="Table of content with  markdown links pointing to each section (## Titre de section {{#mon-ancre-personnalisee}})",
        default_factory=list
    )

    report_sections: List[ReportSection] = Field(
        description="Detailed report sections"
    )
    
    sources: List[ArticleFeed] = Field(
        description="All source used in the report",
        default_factory=list
    )
