import litellm

original_completion = litellm.completion

def patched_completion(*args, **kwargs):
    if "stop" in kwargs:
        print("[🛡️ PATCH] Suppression du paramètre 'stop' pour compatibilité o4-mini")
        del kwargs["stop"]
    return original_completion(*args, **kwargs)

litellm.completion = patched_completion