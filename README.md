# pycode

A Claude Code-style terminal coding agent that works with **any OpenAI-compatible API** (OpenAI, Groq, Gemini, OpenRouter, DeepSeek, Mistral, Together) or **local model** (Ollama, LM Studio, llama.cpp, vLLM). Bring your own key.

## Install

```bash
pip install -r requirements.txt
```

## Run

Just start it. With no provider configured it asks which one to use, then asks for your API key (hidden as you type) and offers to save it:

```bash
python pycode.py                  # pick provider, paste key
python pycode.py --provider groq  # skip the menu; asks for the key if none is set
python pycode.py --ask-key        # always ask for the key, ignoring env vars/config
```

### Using a provider that isn't in the list

Pick **custom** in the menu (or run `pycode --choose` to bring the menu back, or `/custom` inside a session). You enter three things:

1. **Base URL**: the provider's OpenAI-compatible endpoint, e.g. `https://api.example.com/v1`. If you paste the full `.../chat/completions` URL, the ending is trimmed for you.
2. **Model name**: exactly as the provider names it.
3. **API key**: hidden as you type. Leave it blank for servers that need none.

You can save these, then start it again later with `pycode --provider custom`. Without the menu: `pycode --provider custom --base-url https://api.example.com/v1 --model my-model`.

### Picking a valid model

Model names change often. Inside a session, `/models` lists what your provider offers (`/models llama` filters), and `/model <name>` switches to one. A "404 model not found" error means the name is wrong or retired.

### Making a choice stick

`/model` and `/provider` only last for the current session. Run `/save` to make the current provider and model your default. Saving a custom provider (the "Save these settings" question) makes it the default straight away.

### If a provider gives errors

`/test` inside a session tries a plain request, streaming, tool calling, and streaming with tools, and tells you which one the provider rejects. pycode needs tool calling to work as an agent, so a model that rejects it can't be used. Pick another model with `/models`.

`pycode --debug` (or `/debug` inside a session) prints every HTTP request and response with the key redacted. This shows exactly what is sent, which helps when a provider returns an unexplained error. `/test` also shows how many characters your key has, so you can compare it with the one in your provider's dashboard.

A saved key goes in `~/.pycode/config.json` as plain text (file permissions set to owner-only). Say no at the save prompt to be asked every run.

Other ways to supply a key:

```bash
# Hosted provider: set its key, then go
export GROQ_API_KEY=...            # Windows (PowerShell): $env:GROQ_API_KEY="..."
python pycode.py --provider groq

# Local model via Ollama
ollama pull qwen2.5-coder:7b
python pycode.py --provider ollama --model qwen2.5-coder:7b

# Any other OpenAI-compatible endpoint
python pycode.py --provider custom --base-url http://host:8000/v1 --api-key sk-... --model my-model

# One-shot
python pycode.py -p "add type hints to utils.py"
```

Built-in providers and their key env vars: `openai` (OPENAI_API_KEY), `groq` (GROQ_API_KEY), `gemini` (GEMINI_API_KEY), `openrouter` (OPENROUTER_API_KEY), `deepseek` (DEEPSEEK_API_KEY), `mistral` (MISTRAL_API_KEY), `together` (TOGETHER_API_KEY), `ollama`, `lmstudio` (no key).

Default model names go stale quickly, so pass `--model` or set one in the config.

## Config (optional): `~/.pycode/config.json`

```json
{
  "provider": "groq",
  "mode": "ask",
  "providers": {
    "groq":   { "api_key": "gsk_...", "model": "llama-3.3-70b-versatile" },
    "ollama": { "model": "qwen2.5-coder:7b" },
    "custom": { "base_url": "http://host:8000/v1", "api_key": "sk-...", "model": "my-model" }
  }
}
```

Priority: command-line flags > environment variables > config file > defaults. Env vars are safer than putting keys in the config file or on the command line.

## Tools the model gets

`read_file`, `write_file`, `edit_file` (exact string replace), `list_dir`, `glob`, `grep`, `bash`.

## Permissions

| Mode    | Behaviour                                                        |
|---------|------------------------------------------------------------------|
| `ask`   | Confirm every file write/edit (with diff) and every shell command |
| `edits` | Auto-accept file edits, still confirm shell commands             |
| `auto`  | No prompts. Only use in a throwaway or version-controlled project |

At a prompt: `y` allow, `n` deny, `a` always allow that tool this session, or type feedback to deny and tell the model why.

File tools are restricted to the project directory (override with `--allow-outside`). `bash` is **not** sandboxed, so review commands in `ask` mode.

## Slash commands

`/help`, `/mode`, `/models`, `/model`, `/provider`, `/custom`, `/save`, `/test`, `/debug`, `/compact`, `/clear`, `/exit`. Ctrl-C interrupts the current turn.

## Project instructions

Put notes for the agent in `PYCODE.md` (or `AGENTS.md` / `CLAUDE.md`) in the project root. It is added to the system prompt.

## Notes on local models

Tool calling is the weak spot for small models. Expect malformed calls or loops from ~7B models; prefer Qwen2.5-Coder 14B+/32B or Llama 3.1+ builds with tool support. Invalid tool JSON is returned to the model as an error so it can retry. For small context windows, lower `"context_chars"` in the config (e.g. 40000).