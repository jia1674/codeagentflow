#!/bin/bash
# scripts/start_ollama.sh

set -e

ollama serve &
sleep 5
ollama pull qwen2.5-coder:7b

echo "Ollama ready with qwen2.5-coder:7b"
