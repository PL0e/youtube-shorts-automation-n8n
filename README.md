# Daily AI YouTube Short: real production case study (n8n + Gemini + Python)

This is the automation I run for my own faceless YouTube channel, **Retire Well Abroad**. Every day at 1 PM it turns the next idea in a queue into a finished, fact-flagged Short script, checks it against the channel's rules, emails me a review with Approve and Skip buttons, and after approval builds the video.

```mermaid
flowchart TD
  A[1 PM daily] --> B[Pick next idea from queue]
  B --> C{Idea waiting?}
  C -- yes --> D[Gemini writes the Short<br/>JSON: hook, beats, title, facts to check]
  D --> E[Python checker<br/>length, money in USD, twist,<br/>question, banned words]
  E --> F{Passed?}
  F -- no, up to 3x --> D
  F -- yes --> G[Picture plan sheet]
  G --> H[Review email<br/>Approve / Skip buttons]
  H --> I[Webhook: approve]
  I --> J[Build the Short<br/>voice, captions, stock footage]
  J --> K[Email: ready to upload]
```

## The problem
Making a Short by hand means researching the idea, writing a 30-45 second script in a fixed story structure, checking facts, finding footage, recording the voice-over, adding captions and exporting. That is too much repetitive work to do every day.

## The solution
| Part | How |
|---|---|
| Orchestration | n8n: schedule, webhook buttons, retries, email |
| Writing | Gemini (JSON mode) with a rules prompt ([`helper/prompt.md`](helper/prompt.md)): Surprise → Stakes → Problem → Twist → Answer |
| Quality gate | [`helper/shorts_auto.py`](helper/shorts_auto.py) rejects scripts that break channel rules (word count 65-105, US dollars only, needs a twist and a question, banned phrases) and sends the reason back to Gemini for a rewrite, up to 3 tries |
| Human in the loop | Review email with a picture plan and **Approve / Skip** buttons (token-protected webhook) |
| Production | Python video builder: TTS voice, word-timed captions, stock footage and Wikimedia photos, hook banner, outro |

## Results (first 2 weeks of the channel)
- The daily work became **one review email**: read the script, check the facts list and the picture plan, click Approve.
- The channel's Shorts (built with this pipeline and its manual predecessor) got **3,100+ views from the Shorts feed** in the first two weeks (YouTube Analytics).
- Those Shorts held **62-72% average view percentage**.
- Every script ships with a `facts_to_check` list. The AI drafts, a human verifies.

## Security details worth noting
- The email buttons call a webhook with a random per-Short token, and the inputs are sanitized before reaching the shell (`replace(/[^a-z0-9-]/g, '')`).
- No API keys in the workflow. Credentials live in n8n's encrypted credential store.

## Files
- `workflow.json`: the n8n workflow (personal paths and emails replaced with placeholders)
- `helper/shorts_auto.py`: queue, checker, approval and build commands (one JSON line out per call)
- `helper/prompt.md`: the writing rules given to Gemini

The video builder itself (`make_short.py`) is not included. It's specific to my channel's assets.

## Tech
n8n (Schedule, Execute Command, Webhook, IF, Code, Email) · Gemini API · Python · FFmpeg · YouTube Analytics

---
Built by Glendell Dia, AI automation & web specialist. [Hire me / contact](https://github.com/PL0e)
