# utils/markdown_toc.py

import re
import unidecode

def slugify_anchor(title: str) -> str:
    # Supprimer les emojis et caractères non-ASCII
    title = re.sub(r"[^\x00-\x7F]+", "", title)
    slug = unidecode.unidecode(title.lower())
    slug = re.sub(r"[^\w\s-]", "", slug)  # Supprime ponctuation
    slug = re.sub(r"\s+", "-", slug)      # Remplace espaces par des tirets
    return f"#{slug.strip('-')}"          # Supprime tirets en trop

def extract_titles(markdown: str):
    pattern = re.compile(r"^(#{2,3})\s+(.+)", re.MULTILINE)
    return pattern.findall(markdown)

def generate_toc(titles):
    toc_lines = ["## Table des matières\n"]
    for level, title in titles:
        anchor = slugify_anchor(title)
        if level == "##":
            toc_lines.append(f"- [{title}]({anchor})")
        elif level == "###":
            toc_lines.append(f"  - [{title}]({anchor})")
    return "\n".join(toc_lines)

def generate_toc_bug(titles):
    toc_lines = ["## 📚 Table des matières\n"]
    last_section_emoji = ""

    for level, title in titles:
        anchor = slugify_anchor(title)
        is_section = level == "##"
        
        # Nettoyage visuel : extraire l'emoji s'il existe
        emoji_match = re.match(r"^([^\w\s]{1,2})\s+", title)
        emoji = emoji_match.group(1) if emoji_match else ""

        if is_section:
            last_section_emoji = emoji
            toc_lines.append(f"### {title}")
        else:
            # Ne pas répéter l'emoji dans les sous-titres
            title_clean = title[len(last_section_emoji):].strip() if title.startswith(last_section_emoji) else title
            toc_lines.append(f"- [{title_clean}]({anchor})")
    
    return "\n".join(toc_lines)


def inject_toc(markdown: str, toc: str) -> str:
    # Remplace la section existante ou injecte sous le premier H1
    if "## Table des matières" in markdown:
        markdown = re.sub(
            r"## Table des matières.*?(?=\n## )",
            toc + "\n",
            markdown,
            flags=re.DOTALL
        )
    else:
        markdown = re.sub(r"(# .+?\n+)", r"\1" + toc + "\n\n", markdown, count=1)
    return markdown

def inject_anchors(markdown: str) -> str:
    """
    Injecte des balises HTML <a name="..."> après chaque titre de niveau 3 (###) ou 2 (##)
    pour assurer la compatibilité des ancres markdown avec tous les lecteurs.
    """
    lines = markdown.splitlines()
    updated_lines = []
    for line in lines:
        updated_lines.append(line)
        if line.startswith("### ") or line.startswith("## "):
            title = line[4:]
            anchor = slugify_anchor(title)[1:]  # Remove the '#'
            updated_lines.append(f'<a name="{anchor}"></a>')
    return "\n".join(updated_lines)

def inject_toc_from_file(input_path: str, output_path: str):
    with open(input_path, "r", encoding="utf-8") as f:
        content = f.read()
    content = inject_anchors(content)
    titles = extract_titles(content)
    toc = generate_toc(titles)
    new_content = inject_toc(content, toc)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(new_content)      
