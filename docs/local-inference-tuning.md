# Local inference tuning: Qwen4 35B-A3B

What makes Illiana's local model fast on this machine (Apple M4 Max, 48 GB
unified memory), engine by engine. Measured, not quoted: each row says where
its number came from.

## How it is measured

- **Decode:** tokens/s writing a reply, read from the engine's own timings.
  Two prompts, 500 tokens each, thinking off: prose (a budgeting essay) and
  code (a Python module). The second of two runs counts.
- **Turn:** wall time of one of her real questions through the app
  (`agents test finance-assistant -m ...`), tools and all. Ten questions,
  graded against the figures her tools return (the graded set in the bench's
  `gauntlet.py`). A wrong grade is checked against the full reply first: the
  data moves (a new charge, the review queue shrinking).
- **One engine at a time:** the model is 35 GB as a GGUF and about 20 GB as
  MLX; two engines holding it do not fit.

The app runs one engine (`INFERENCE_ENGINE`). A test turn points at another
without changing `.env` or the database:

```bash
docker exec -e INFERENCE_ENGINE=llamacpp -e AI_PROVIDER=llamacpp -e AI_MODEL=qwen4-gguf \
  aegis-steward-webserver-1 aegis-steward agents test finance-assistant -m "What's my net worth?"
```

## Results

| Engine | Model file | Setup | Decode prose | Decode code | Turn median | Correct |
|---|---|---|---|---|---|---|
| Splash 1.7.7 | mlx-community/Qwen4-35B-A3B-4bit | default (drafts with DFlash2), thinking cap 512 | - | - | 7.1-8.5 s | ~48/50 |
| llama.cpp b13004 | unsloth Qwen4-35B-A3B-UD-Q4_K_M (2 parts) | `-fa on -np 1`, no drafting | 70 tok/s | 70 tok/s | 12.6 s | 10/10 |
| llama.cpp b13004 | same | + `--spec-type draft-mtp --spec-draft-n-max 1` | 80 tok/s | 92 tok/s | 12.2 s | 10/10 |
| llama.cpp b13004 | same | + MTP, 2 drafts | 78 tok/s | 95 tok/s | - | - |
| Ollama 0.40.21 | - | - | - | - | - | to test |

Splash's turn numbers are from the earlier graded gauntlet (2026-12-06), on
an older copy of the data; its decode is not measured yet.

MTP sped up writing but barely moved the turn (12.6 s to 12.2 s): writing
is a small share of a turn. The rest is the app running tools between calls
and the model reading each call's new tokens (the cached prefix is reused).

Cold start on llama.cpp: 18 s to load the model, 48 s for the first turn
(it reads her whole 34k-token prompt). Later turns reuse the cached prefix.

### Reading the prompt (llama.cpp)

Her real first request (37,844 tokens, 12 tools), read cold (a fresh prefix
each run), two runs each, MTP on unless noted:

| Batch flags | Prompt read | Time |
|---|---|---|
| default (`-b 2048 -ub 512`) | 850-910 tok/s | 42-45 s |
| `-ub 256` | 550-615 tok/s | 62-69 s |
| `-ub 1024` | 620-775 tok/s | 49-61 s |
| `-b 2048 -ub 2048` | 675-690 tok/s | 55-56 s |
| `-b 4096 -ub 4096` | 725-735 tok/s | 51-52 s |
| default, MTP off | 715-785 tok/s | 48-53 s |

The default is the fastest; nothing to set. MTP does not slow the read (the
run without it was slower, within the noise). A cold read costs about 45 s
on llama.cpp, so what keeps turns near 12 s is not re-reading: the cached
prefix between calls and the warm slot files.

### Other models on the same setup (llama.cpp, 2026-12-07)

Same graded round, same router (`-fa on -np 1`, 65k context):

| Model | Shape | Cold read (her prompt) | Decode in a turn | Turn median | Correct |
|---|---|---|---|---|---|
| Qwen4 35B-A3B (UD-Q4_K_M) | MoE, 3B active, MTP 1 | ~45 s (850 tok/s) | 80-92 tok/s | 12.2 s | 10/10 |
| Qwen 3.8 27B (Ollama Q4_K_M) | dense; no MTP (tagged name, see below) | 225 s (151 tok/s) | 14 tok/s | 48.2 s | 10/10 (one reply rounded to dollars) |
| Inkling 2 Mini (Ollama Q4_K_M) | MoE, 128 experts, 8 used (3.4B active); the middle 12 of 24 layers run three times | 800 s (50 tok/s) | 4.5 tok/s | 180 s | 9/10 (McDonald's total wrong) |

Little of the Qwen4 tuning carries over. Inkling has no MTP head. Qwen 3.8
has one but runs without it here (its tagged name, below); with it, it wrote
31 tok/s against 25 in a direct test, which does not close the gap. Qwen 3.8
is dense (27B weights touched per token against Qwen4's 3B), so it is slower
at both reading and writing; its 14 tok/s matches the 12.9 measured on
2026-11-26. Nothing was left on the table there: Qwen4 is 4x faster.

Retested after a Docker reset cleared the memory pressure (2026-12-07,
11:35): with swap clear Qwen 3.8 read at 127-165 tok/s and wrote at 20
(against 14 in swap), but Inkling still read at 26-29 tok/s and wrote at
4.5. So memory is not Inkling's problem. llama.cpp's Metal backend cannot
run Inkling's attention (its indexed relative-position bias) in flash
attention, so it falls back to unfused attention or the CPU, with a compute
buffer near 10 GB at 64k. The fix is open and unreviewed: ggml-org/llama.cpp
PR #32808 (on an M5 Max at a 64k prompt it took prefill from 391 to 1011
tok/s and decode from 12 to 42). Not in b13004 (a105b19). Until it lands
Inkling belongs on MLX (Splash), or on a llama.cpp built with that PR.

Same day, same conversation sizes (about 1,385 tokens written): Qwen4 took
20 s, Qwen 3.8 82 s.

A tagged file name (`qwen3.8:27b`) gets no MTP preset: llama.cpp
upper-cases a preset's tag, which makes it a second model. A section keyed
by the file's path with `dedup-cache-models = true` lists it twice too
(tried 2026-12-07). So Ollama's models are linked under untagged names
(`qwen3.8-27b`, since 2026-12-07; `inference link-ollama` moves an older
tagged link), and Qwen 3.8's MTP head (`nextn_predict_layers` = 1) drafts.
A file you name with a tag yourself still runs without it.

## The tuning checklist

The Qwen4 tuning video's points (2026-12-06), checked against this machine. Most of
it is about placing the model across a graphics card and system RAM. On
unified memory there is one pool, so those parts do not apply here.

| Point | Here | Status |
|---|---|---|
| Move off Ollama to llama.cpp (Ollama ran under half the speed on a 3090) | Off Ollama since Splash; llama.cpp tested here | done |
| One slot, not four (`-np 1`) | `LLAMACPP_ARGS` has `-np 1`; the server logs `n_slots = 1` | done |
| MTP drafting at 1-2 drafts (the default of 3 can erase the gain) | Was off: the GGUF's MTP head loaded as "unused tensor". Now on at 1 draft | done 2026-12-06 |
| llama.cpp built on or after Dec 4 (new tokenizer) | b13004 loads and answers | done |
| Engram table in RAM or on NVMe, never SATA | Unified memory: already in RAM. Splash has `--ple-memory` for the same table | n/a |
| Experts in system RAM with a GPU expert cache (`--n-cpu-moe`) | Unified memory: no split to make | n/a |
| 16-bit KV cache when the context fits (quantized KV is slower on NVIDIA) | Default f16 at 65k context | done |
| Reasoning effort high, not xhigh (xhigh thinks ~3x longer, no better) | Thinking capped at 512 tokens per reply on both engines | done (stricter) |
| Presence penalty 1.5 / min_p 0.01 against loops on small quants | We run the model card's sampling; no loops seen at Q4 | not needed |
| Files from Qwen, ggml-org or unsloth only | GGUF is unsloth's UD-Q4_K_M; MLX is mlx-community | done |
| Mac: OMLX until MLX LM support merges | Splash serves MLX natively | done (Splash) |

What the video undersells for us: her turns are long tool loops. Each
question makes several calls on the same 34k-token prompt, so prefix reuse
(the cache) matters as much as decode speed; without it each call would be a
45 s cold read.

## Still to test

- Splash's cold prompt read on the same request (likely where its lead is).

- Splash decode with the same two prompts, and whether its draft count is tunable.
- Ollama on the same graded round (expected slowest; the video's 4-draft default).
- llama.cpp turn time with MTP at 2 drafts, if tool-call turns (structured
  output) gain more than prose loses.
