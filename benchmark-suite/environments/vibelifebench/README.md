# VibeLifeBench with CoreAgent

The RQ1 adapter runs the 20 public native-format `eval_set` tasks through Terrarium. The upstream task code applies world changes, delivers events and scores the resulting state. CoreAgent receives public workspace instructions, delivered events and results from the task's mock MCP tools.

## Prepare the environment

Run from the repository root with Git, `uv` and a running Docker daemon. The launcher downloads the pinned checkout, applies the mock-server Dockerfile patch in the cache, materializes the 137 native service seeds and installs the upstream Python lock. The first preflight reports any images still missing.

```sh
bash experiments/RQ1/run_benchmark.sh vibelifebench --prepare-only
bash .cache/benchmarks/vibelifebench/build_images.sh
docker pull python@sha256:e41613d42d4891e4930f79523f93f81bbc7632584ec65e36ab055f41a800b41e
bash experiments/RQ1/run_benchmark.sh vibelifebench --prepare-only
```

Preflight uses no model credentials. If you already have a checkout at the pinned revision, use `--vlb-root /absolute/path/to/VibeLifeBench`. Use `git apply --unidiff-zero` with the [Dockerfile patch](servers_exclude_newer.patch), then run the checkout's `scripts/materialize_envs.py` before using that option. See [source.json](source.json) for the exact VibeLifeBench, Terrarium and adapter-source commits.

## Run a selected native task

```sh
bash experiments/RQ1/run_benchmark.sh vibelifebench \
  --tasks broadcast_exam_posture_breathing_32d \
  --key-file /absolute/path/to/openai-key.txt
```

Omitting `--tasks` selects all 20 native tasks. Use `--help` for trial counts, concurrency, the per-trial call budget and the per-delivery decision limit. The default model is `gpt-6-luna` through the repository's OpenAI Responses client. Output under `outputs/RQ1/vibelifebench_core/` includes native scores, trial and delivery status, usage, source snapshots and a restoration manifest.

The container supplies only file storage for CoreAgent. The clock stays at the delivered event timestamp while the core handles that event. The host wakes the core on delivered events, so a scheduled task can run when the next event reaches its due time. Native workspace policy governs authorization for simulated business operations. The Harbor-only tasks use a separate runner format. Historical OpenClaw and sibling-repository scores use their original configurations.
