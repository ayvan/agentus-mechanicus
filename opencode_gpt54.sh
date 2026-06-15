#!/bin/bash

# Запуск opencode с моделью Gemini через LiteLLM
exec opencode --model litellm/gpt-5.4 "$@"