from datetime import datetime, timedelta, timezone
from bs4 import BeautifulSoup
import re

def format_hms(seconds: float) -> str:
    """Convertit un temps en secondes en chaîne hh:mm:ss."""
    secs = int(seconds)
    h, rem = divmod(secs, 3600)
    m, s   = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"

def get_next_iteration(hour: int, minute: int) -> datetime:
    # Récupérer la date et l'heure actuelle
    now = datetime.now()

    # Créer une nouvelle datetime avec l'heure donnée et le jour actuel
    next_time = now.replace(hour=hour, minute=minute, second=0, microsecond=0)

    # Si l'heure de la prochaine itération est déjà passée dans la journée,
    # on ajoute un jour à la date pour obtenir la prochaine occurrence
    if next_time <= now:
        next_time += timedelta(days=1)

    # Retourner l'objet datetime
    return next_time


def date_to_iso(date_str, include_timezone=True):
    """
    Convertit une chaîne de date du format 'MM/DD/YYYY, HH:MM AM/PM, +XXXX UTC'
    en format ISO (YYYY-MM-DDTHH:MM:SS+00:00 ou YYYY-MM-DDTHH:MM:SS).
    
    Args:
        date_str (str): la chaîne de date à convertir
        include_timezone (bool): si True, ajoute le timezone UTC à la sortie
    
    Returns:
        str: la date au format ISO
    """
    # Extraire la partie date et heure
    date_part, time_part, *_ = [x.strip() for x in date_str.split(',')]
    datetime_str = f"{date_part} {time_part}"
    
    # Convertir en objet datetime
    dt = datetime.strptime(datetime_str, "%m/%d/%Y %I:%M %p")
    
    # Ajouter la timezone UTC si demandé
    if include_timezone:
        dt = dt.replace(tzinfo=timezone.utc)
        return dt.isoformat()
    else:
        return dt.isoformat()

def convert_relative_text_to_date(texte):
    """
    Convertit une phrase de type 'il y a x jours', 'il y a x minutes' ou 'il y a x heures'
    en datetime relatif à la date et l'heure actuelles.
    """
    texte = texte.lower().strip()
    maintenant = datetime.now()

    # Dictionnaire de correspondance unité -> argument timedelta
    correspondances = {
        "minute": "minutes",
        "minutes": "minutes",
        "heure": "hours",
        "heures": "hours",
        "jour": "days",
        "jours": "days"
    }

    # Expression régulière pour extraire le nombre et l’unité
    match = re.search(r"il y a\s+(\d+)\s+(minute|minutes|heure|heures|jour|jours)", texte)
    if not match:
        raise ValueError(f"Format de texte non reconnu : {texte}")

    valeur = int(match.group(1))
    unite = match.group(2)

    # Création du timedelta avec la bonne unité
    kwargs = {correspondances[unite]: valeur}
    date_relative = maintenant - timedelta(**kwargs)
    return date_relative

def extract_relative_date_bing(element: BeautifulSoup) -> datetime:
    """
    Extrait une date de publication relative ("2 j", "3 h") d'un élément BeautifulSoup.
    Retourne une datetime en UTC.
    """
    try:
        # Recherche un span avec une indication de date
        time_label = element.find("span", attrs={"aria-label": re.compile(r"Il y a .*")})
        if not time_label:
            time_label = element.find("span", string=re.compile(r"\d+\s*[jh]"))

        if not time_label:
            return datetime.now(timezone.utc)  # fallback

        text = time_label.text.strip().lower()  # ex: "7 j", "2 h"

        match = re.match(r"(\d+)\s*([jh])", text)
        if match:
            value, unit = match.groups()
            value = int(value)
            if unit == "j":
                return datetime.now(timezone.utc) - timedelta(days=value)
            elif unit == "h":
                return datetime.now(timezone.utc) - timedelta(hours=value)

        return datetime.now(timezone.utc)  # fallback
    except Exception as e:
        print(f"Erreur parsing date relative : {e}")
        return datetime.now(timezone.utc)

