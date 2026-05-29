from datetime import datetime
import json
import os
import time

def printProgressBar (iteration, total, prefix = '', suffix = '', decimals = 1, length = 100, fill = '█', printEnd = "\r", startTimeStamp= datetime.now()):
    """
    Call in a loop to create terminal progress bar
    @params:
        iteration   - Required  : current iteration (Int)
        total       - Required  : total iterations (Int)
        prefix      - Optional  : prefix string (Str)
        suffix      - Optional  : suffix string (Str)
        decimals    - Optional  : positive number of decimals in percent complete (Int)
        length      - Optional  : character length of bar (Int)
        fill        - Optional  : bar fill character (Str)
        printEnd    - Optional  : end character (e.g. "\r", "\r\n") (Str)
    """
    num_percent=100 * (iteration / float(total))    
    if(num_percent>100):
        num_percent=100

    percent = ("{0:." + str(decimals) + "f}").format(num_percent)
    filledLength = int(length * iteration // total)
    bar = fill * filledLength + '-' * (length - filledLength)

    currentTimeStamp= datetime.now()

    deltaElapsedTime = currentTimeStamp-startTimeStamp
    totalTime= ((deltaElapsedTime*total)/iteration)
    remainingTime=((deltaElapsedTime*total)/iteration)-deltaElapsedTime

    totalTimeStr= str(totalTime)
    remainingTimeStr=str(remainingTime)

    print(f'\r{prefix} |{bar}| {percent}% {suffix} | Remain : {remainingTimeStr} | Tot. time: {totalTimeStr}', end = printEnd)
    # Print New Line on Complete
    if iteration == total: 
        print()

def load_hash_db(filepath):
    if not os.path.exists(filepath):
        print(f"❌ Error unexisting hash database from {filepath}. Return empty list ")
        return []

    with open(filepath, "r", encoding="utf-8") as f:
        try:
            data = json.load(f)
            if isinstance(data, list) and all(isinstance(e, dict) and "id" in e for e in data):
                return data  # liste d'objets complets
            else:
                print (f"❌ Error loading hash database from {filepath}. It may be corrupted or not in the expected format.")
                return []
        except Exception as e:
            print (f"❌ Error loading hash database from {filepath}. It may be corrupted or not in the expected format.")
        return []

def save_hash_db(filepath, hash_set):
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(list(hash_set), f, indent=2, ensure_ascii=False)
        print(f"✅ Hash database saved to {filepath}")

def should_exclude_url(url: str, filter_sites: list) -> bool:
    return any(bad_domain in url for bad_domain in filter_sites)
