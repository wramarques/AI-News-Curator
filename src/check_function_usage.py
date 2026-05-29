"""
Script de vérification des usages de clean_article_data_for_llm
"""

import os
import sys

def check_function_usage():
    """
    Vérifie que la fonction clean_article_data_for_llm est bien utilisée dans le code
    """
    print("🔍 Vérification de l'usage de clean_article_data_for_llm\n")
    
    # Fichiers à vérifier
    files_to_check = [
        "c:\\Git\\buzz_weekly_crew_bitbucket\\src\\buzz_weekly_crew\\crew.py",
        "c:\\Git\\buzz_weekly_crew_bitbucket\\src\\buzz_weekly_crew\\flow.py"
    ]
    
    function_name = "clean_article_data_for_llm"
    import_statement = "from tools.tools_debug import clean_article_data_for_llm"
    
    for file_path in files_to_check:
        if not os.path.exists(file_path):
            print(f"❌ Fichier non trouvé: {file_path}")
            continue
            
        print(f"📄 Vérification: {os.path.basename(file_path)}")
        
        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                content = f.read()
                
            # Vérifier l'import
            has_import = import_statement in content
            
            # Compter les usages
            usage_count = content.count(function_name)
            # Exclure l'import de la compte
            if has_import:
                usage_count -= 1
            
            print(f"   ✅ Import présent: {has_import}")
            print(f"   ✅ Nombre d'usages: {usage_count}")
            
            if has_import and usage_count > 0:
                print(f"   🎯 Fonction correctement intégrée!")
            elif not has_import:
                print(f"   ⚠️  Import manquant")
            elif usage_count == 0:
                print(f"   ⚠️  Fonction importée mais pas utilisée")
                
            print()
                
        except Exception as e:
            print(f"   ❌ Erreur lors de la lecture: {e}")
            print()
    
    print("🏁 Vérification terminée.")


def show_usage_examples():
    """
    Montre des exemples d'usage de la fonction
    """
    print("💡 Exemples d'usage intégrés dans le code:\n")
    
    examples = [
        {
            "fichier": "crew.py",
            "ligne_approx": "~103",
            "code": """# Nettoyer les données pour alléger le contexte LLM
data = clean_article_data_for_llm(data)

# Validation avec Pydantic
article = ArticleFeed.model_validate(data)"""
        },
        {
            "fichier": "flow.py", 
            "ligne_approx": "~415",
            "code": """# Nettoyer les données pour alléger le contexte LLM
jsonObj = clean_article_data_for_llm(jsonObj)
articleFeed = ArticleFeed.model_validate(jsonObj)"""
        }
    ]
    
    for i, example in enumerate(examples, 1):
        print(f"📝 Exemple {i} - {example['fichier']} (ligne {example['ligne_approx']}):")
        print("```python")
        print(example['code'])
        print("```")
        print()


if __name__ == "__main__":
    check_function_usage()
    print()
    show_usage_examples()