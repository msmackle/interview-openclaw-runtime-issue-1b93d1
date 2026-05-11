# Customer ticket: "OpenClaw keeps dying on us"

## The ticket

> **Subject:** OpenClaw service keeps dying — no errors, just disappears
> **From:** ops@northwind-internal.example
> **Priority:** P2
>
> Hi support,
>
> We deployed the OpenClaw runtime container per your getting-started guide
> and it works fine when we run a few test invocations by hand. But the
> moment we point real traffic at it (we batch a handful of agent runs in
> parallel from our scheduler), the container disappears within a minute or
> two.
>
> Things we've checked:
> - The application logs don't show any error before it goes away. The last
>   log line we see is just a normal `run.allocated` event.
> - We don't see anything obviously wrong in the `docker compose logs`
>   output — it just stops.
> - Restarting the container brings it back up cleanly. Same problem on the
>   next burst of traffic.
> - Our network team checked — endpoints we depend on are reachable.
> - We're running on a recent Docker Desktop install. Same shape on a Linux
>   host one of our engineers tried it on, so we don't think it's macOS.
>
> We need this stable by end of week. Can you help us figure out what's going
> on?
>
> — Sam (Northwind Ops)

---

## Your job

You are the support engineer assigned this ticket. Reproduce the failure,
diagnose the root cause, and provide a working fix.

You should record a short Loom (or equivalent screen recording) walking
through:

1. **How you reproduced the customer's failure.**
2. **The diagnostic steps you ran**, in order, and what each one told you.
3. **Your hypothesis** at the moment you formed it, and what you did to
   confirm or rule it out.
4. **The fix** — what you changed, why, and how you verified it.
5. **What you'd recommend the customer change operationally** so this
   doesn't bite them again.

We are at least as interested in *how* you reason as in whether you land
on the answer. Talk through dead ends. If you used an AI tool, tell us
what it suggested and how you decided what to believe.

## What's in this repo

```
README.md             # this file
Dockerfile            # builds the OpenClaw container
docker-compose.yml    # how the customer is running it
app/                  # the OpenClaw runtime source
load/                 # a small Python script that simulates the
                      # customer's "burst of parallel agent runs"
```

## How to run it

You'll need Docker Desktop (or any Docker engine) and Python 3.11+ on the
host you're driving the load from.

```bash
# 1. Bring it up (from the repo root):
docker compose up --build -d

# 2. Sanity-check it's up:
curl -s http://127.0.0.1:18080/healthz

# 3. Send a single invocation by hand — this should succeed:
curl -s -X POST http://127.0.0.1:18080/invoke \
  -H 'content-type: application/json' \
  -d '{"alloc_mb": 50, "hold_seconds": 5}'

# 4. Now reproduce the customer's failure with the load script:
python3 load/load.py --duration 30
#    (no extra deps required — uses stdlib only)

# 5. Watch what happens to the container:
docker ps -a
docker compose logs openclaw
```

Have fun. Don't overthink it — the answer is not exotic.
