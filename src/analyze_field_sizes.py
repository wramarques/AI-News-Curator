"""
Script d'analyse des tailles de champs dans les articles pour optimisation LLM
"""

import json
import os
import sys
from pathlib import Path

# Add the src directory to Python path for testing
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from tools.tools_debug import clean_article_data_for_llm


def analyze_field_sizes_detailed(file_path: str):
    """
    Analyse détaillée des tailles de champs dans un fichier d'article
    """
    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        
        field_analysis = []
        total_size = 0
        
        for field_name, field_value in data.items():
            if isinstance(field_value, str):
                size_bytes = len(field_value.encode('utf-8'))
                size_kb = round(size_bytes / 1024, 2)
                total_size += size_bytes
                
                field_analysis.append({
                    'field': field_name,
                    'size_bytes': size_bytes,
                    'size_kb': size_kb,
                    'length_chars': len(field_value),
                    'is_large': size_bytes > 5120,  # > 5Ko
                    'preview': field_value[:100] + "..." if len(field_value) > 100 else field_value
                })
        
        # Trier par taille décroissante
        field_analysis.sort(key=lambda x: x['size_bytes'], reverse=True)
        
        return {
            'file': os.path.basename(file_path),
            'total_fields': len(data),
            'string_fields': len(field_analysis),
            'total_size_bytes': total_size,
            'total_size_kb': round(total_size / 1024, 2),
            'fields': field_analysis,
            'large_fields_count': sum(1 for f in field_analysis if f['is_large'])
        }
        
    except Exception as e:
        return {
            'file': os.path.basename(file_path),
            'error': str(e)
        }


def analyze_directory_fields(directory_path: str, max_files: int = 5):
    """
    Analyse les champs de plusieurs fichiers et génère un rapport détaillé
    """
    print(f"🔍 Analyse détaillée des champs dans: {directory_path}")
    print(f"📊 Limite d'analyse: {max_files} fichiers")
    print("=" * 100)
    
    if not os.path.exists(directory_path):
        print(f"❌ Le répertoire {directory_path} n'existe pas")
        return
    
    json_files = [f for f in os.listdir(directory_path) if f.endswith('.json')]
    
    if not json_files:
        print("❌ Aucun fichier JSON trouvé")
        return
    
    json_files = json_files[:max_files]
    
    all_field_stats = {}
    total_large_fields = 0
    
    for file_name in json_files:
        file_path = os.path.join(directory_path, file_name)
        result = analyze_field_sizes_detailed(file_path)
        
        if 'error' in result:
            print(f"❌ {result['file']}: {result['error']}")
            continue
        
        print(f"\n📄 Fichier: {result['file']}")
        print(f"   📊 Champs totaux: {result['total_fields']} | Champs texte: {result['string_fields']} | Taille totale: {result['total_size_kb']}Ko")
        
        if result['large_fields_count'] > 0:
            print(f"   ⚠️  Champs volumineux (>5Ko): {result['large_fields_count']}")
            total_large_fields += result['large_fields_count']
        
        print("   📋 Détail des champs (par taille décroissante):")
        
        for field in result['fields']:
            status_icon = "🔴" if field['is_large'] else "🟢" if field['size_kb'] > 1 else "🔵"
            status_text = "SUPPRIMÉ" if field['is_large'] else f"{field['size_kb']}Ko"
            
            print(f"      {status_icon} {field['field']:<15} | {status_text:<10} | {field['length_chars']:>6} chars")
            
            if field['is_large']:
                print(f"         📝 Aperçu: {field['preview'][:80]}...")
        
        # Accumulation des statistiques globales
        for field in result['fields']:
            field_name = field['field']
            if field_name not in all_field_stats:
                all_field_stats[field_name] = {
                    'total_size': 0,
                    'max_size': 0,
                    'min_size': float('inf'),
                    'count': 0,
                    'large_count': 0
                }
            
            stats = all_field_stats[field_name]
            stats['total_size'] += field['size_bytes']
            stats['max_size'] = max(stats['max_size'], field['size_bytes'])
            stats['min_size'] = min(stats['min_size'], field['size_bytes'])
            stats['count'] += 1
            if field['is_large']:
                stats['large_count'] += 1
    
    # Rapport global
    print("\n" + "=" * 100)
    print("📈 RAPPORT GLOBAL DES CHAMPS")
    print("=" * 100)
    
    # Trier les champs par taille moyenne décroissante
    sorted_fields = sorted(
        all_field_stats.items(), 
        key=lambda x: x[1]['total_size'] / x[1]['count'], 
        reverse=True
    )
    
    print(f"🔧 Champ               | Occurrences | Taille moy. | Taille max. | Prob. >5Ko")
    print("-" * 80)
    
    for field_name, stats in sorted_fields:
        avg_size_kb = round((stats['total_size'] / stats['count']) / 1024, 2)
        max_size_kb = round(stats['max_size'] / 1024, 2)
        large_probability = round((stats['large_count'] / stats['count']) * 100, 1)
        
        risk_icon = "🔴" if large_probability > 50 else "🟡" if large_probability > 10 else "🟢"
        
        print(f"{risk_icon} {field_name:<17} | {stats['count']:>11} | {avg_size_kb:>10}Ko | {max_size_kb:>10}Ko | {large_probability:>8}%")
    
    print("\n🎯 Recommandations:")
    high_risk_fields = [name for name, stats in sorted_fields if (stats['large_count'] / stats['count']) > 0.1]
    
    if high_risk_fields:
        print(f"   🔴 Champs à risque élevé (>10% de probabilité >5Ko): {', '.join(high_risk_fields)}")
        print("      → Ces champs devraient être systématiquement surveillés")
    
    if total_large_fields > 0:
        print(f"   ⚠️  Total de {total_large_fields} champs volumineux détectés sur {len(json_files)} fichiers")
        print("      → L'optimisation avec clean_article_data_for_llm() est recommandée")
    else:
        print("   ✅ Aucun champ volumineux détecté - optimisation déjà effective ou données légères")


def main():
    """
    Fonction principale d'analyse des champs
    """
    print("📏 Analyse des tailles de champs pour optimisation LLM\n")
    
    # Chemins à analyser
    test_directories = [
        "c:\\Git\\buzz_weekly_crew_bitbucket\\cache\\IA\\feeds",
        "c:\\Git\\buzz_weekly_crew_bitbucket\\cache\\DA\\feeds", 
        "c:\\Git\\buzz_weekly_crew_bitbucket\\cache\\AC\\feeds"
    ]
    
    for directory in test_directories:
        if os.path.exists(directory):
            analyze_directory_fields(directory, max_files=3)
            print("\n")
        else:
            print(f"⏭️  Répertoire ignoré (n'existe pas): {directory}\n")


if __name__ == "__main__":
    main()