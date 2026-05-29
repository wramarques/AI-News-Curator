#!/bin/sh
# Start Ollama server in background
ollama serve &
SERVE_PID=$!

# Wait until Ollama API is ready
echo "[ollama] Waiting for server to be ready..."
until ollama list > /dev/null 2>&1; do
    sleep 1
done
echo "[ollama] Server ready."

# Pull model if not already present
MODEL="${LOCAL_MODEL_NAME:-ollama/gemma3:1b}"
# Strip "ollama/" prefix if present (ollama CLI doesn't need it)
MODEL_NAME="${MODEL#ollama/}"

if ollama list | grep -q "^${MODEL_NAME}"; then
    echo "[ollama] Model '${MODEL_NAME}' already present, skipping pull."
else
    echo "[ollama] Pulling model '${MODEL_NAME}'..."
    ollama pull "${MODEL_NAME}"
    echo "[ollama] Model '${MODEL_NAME}' pulled successfully."
fi

# Keep serve process in foreground
wait $SERVE_PID
