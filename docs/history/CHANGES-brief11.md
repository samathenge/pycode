# Brief 11: automatic vision, including scanned PDFs

## What changed
- `/vision` has three values, `auto` (default), `on` and `off`; `providers.<name>.vision` takes `true`, `false` or `"auto"`.
  Before, images were sent only when turned on.
- `read_file` on an image, `@image`, and PDF pages without text send pictures, labelled with file and page.
- New modules: `pycode/vision.py` (policy, request building, reading refusals), `pycode/pdfrender.py` (rendering).
- New normal dependency `pypdfium2`, imported only in the rendering process.

## How it works
- A message's `content` stays text; images sit beside it in `_images`, which is never saved.
- Tool images are sent in a user message after the whole group of tool results, with a short assistant message between.
- Newest 5 images are kept. At most 5 page images per call, and 5 images per model step.
- Refusals: "no vision" is remembered in `auto`; a bad image is removed and not remembered; an unexplained 400 is retried
  once without images, and they are kept if that fails too. With a bad image, all images in the chat are removed.
- With images in a request, token usage does not recalibrate the context estimate.
- Error text is stripped of long base64 before it is shown or put in a tool result.

## Safety
Separate process, 30 second timeout, pixel and JPEG size caps, memory limit (rlimit, or a job object on Windows),
existing 25 MB file cap. PDFium's form environment is never initialised. No temporary files.

## System prompt
Unchanged. The `read_file` tool description changed.

## Tests
`tests/test_vision.py`, with a fake provider. Old expectations in `tests/test_images.py` were updated.

## Not tested
- No real model or provider. The refusal patterns in `vision.classify` were written from knowledge of provider error
  wording and not checked against live APIs: OpenAI, OpenRouter, Groq, DeepSeek, Mistral, Gemini, Together, Ollama,
  LM Studio, llama.cpp and vLLM are all untried.
- Windows (including the memory limit and stopping the renderer from a venv) and macOS.
