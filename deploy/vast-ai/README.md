# Vast.ai pilot deployment

Prepared for the official **Ubuntu 22.04 VM** template, **one RTX 4090 24 GB**, on-demand, approximately 64 GB host RAM and 100 GB allocated disk. This runbook does not rent a machine. The selected 24 GB allocation still needs real model loading and measurement.

## Instance selection and access

Use the official [Ubuntu 22.04 VM template](https://cloud.vast.ai/?creator_id=62897&name=Ubuntu+22.04+VM&ref_id=62897), image family `docker.io/vastai/kvm`, SSH launch mode. It provides a full VM for the two Docker Compose containers; do not substitute a standard PyTorch/Jupyter container template. Vast documents VMs as beta, with slower startup and more launch failures than container instances. Register the intended **public** SSH key in the account before VM creation; SSH keys cannot be edited on a running VM. [Official VM guide](https://docs.vast.ai/guides/instances/virtual-machines)

The earlier recommendation was Romania machine **55266**, observed offer **59749059**, about **$0.713/hour with 100 GB disk**, verified, VM-capable and 99.37% listed reliability. It had an end date of **30 November 2026, 23:00 Europe/Vienna**. These are a historical quote, not a reservation or current availability guarantee. Recheck offer ID, machine, GPU count/VRAM, `vms_enabled`, reliability, rental end, total running rate and transfer/storage charges immediately before an explicitly approved rental. Prefer a nearby European host for the first Vienna browser tests; measure actual RTT. Do not substitute a 5090 without resolving its incompatibility with the pinned PyTorch 2.6/CUDA 12.4 environment.

Deployment needs:

- The VM's exact SSH command: host, mapped port, username, and a registered public key whose matching private key is available locally or through the SSH agent. Do not paste private keys into chat.
- Permission for that SSH user to access Docker and, if required, sudo to install/configure Docker Compose, NVIDIA Container Toolkit and uv. The template should supply CUDA/Docker; inspect before changing anything.
- A Gemini key securely provisioned in root `.env` on the VM, with access/quota for the configured conversational and native decision models. Existing key presence locally does not prove those capabilities. No Vast API key is needed if the user provisions the VM manually.
- A permitted English recording for the explicit runtime proof, plus authorization for provider requests when that proof is initiated.
- Approval of the actual offer, budget and test window before renting. This preparation supplies no rental authorization.

No DNS, TLS certificate, Twilio credentials or inbound public application ports are required for the initial SSH-tunneled browser proof. Public HTTPS and phone routing are a later deployment step.

## 1. Prepare locally without renting

From the monorepo root:

```bash
task vast:bundle -- --output /tmp/cadence-vast.tar.gz
# Without Task:
# python3 tools/vast_bundle.py --output /tmp/cadence-vast.tar.gz
```

The bundle includes app source, manifests/locks, deployment files, tests, tools and skills. It excludes installed dependencies, generated builds, symlinks, credentials in `.env*` (except blank examples), key files, databases, recordings and runtime/model/evidence directories. Only `data/business.json` is included from `data/`; it remains fictional sample information. The command prints an archive SHA-256 and refuses to replace an existing archive. Review the contents before upload:

```bash
tar -tzf /tmp/cadence-vast.tar.gz
sha256sum /tmp/cadence-vast.tar.gz
```

Do not put secrets in source files or add them to the archive. No image registry access is required: images build on the VM from `apps/agent/Dockerfile` and `apps/speech/Dockerfile` with root build context. Host Node and the speech Python environment do not need installation outside Docker.

## 2. After a VM is separately authorized and provisioned

Use Vast's actual connection details, not a guessed port or username. Obtain the host-key fingerprint through a trusted channel and verify it; do not disable host-key checking. [Official SSH guide](https://docs.vast.ai/guides/instances/connect/ssh)

The following commands are templates; replace the uppercase placeholders:

```bash
scp -P SSH_PORT /tmp/cadence-vast.tar.gz SSH_USER@SSH_HOST:~/cadence-vast.tar.gz
ssh -p SSH_PORT SSH_USER@SSH_HOST
sha256sum ~/cadence-vast.tar.gz
mkdir -p ~/cadence
cd ~/cadence
tar -xzf ~/cadence-vast.tar.gz
bash tools/vast_preflight.sh
```

Use a fresh deployment directory, not an existing checkout with unknown changes. Compare the remote checksum against the local value before extraction. The preflight is inspection only: it checks Ubuntu 22.04/x86_64, exactly one RTX 4090 with roughly 24 GB VRAM, Docker/Compose access, at least 32 GB RAM and 60 GiB free on the deployment filesystem. These memory/disk checks are conservative pilot allocation checks, not measured model minima. Also check space on Docker's data filesystem if it is mounted separately. Keep the requested 100 GB allocation; increase it only after approval if build/model storage needs more space.

If preflight fails, inspect the specific failure. Follow the official [Docker Ubuntu installation guide](https://docs.docker.com/engine/install/ubuntu/) or [NVIDIA Container Toolkit installation guide](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html) only for missing components. Toolkit configuration may require `sudo nvidia-ctk runtime configure --runtime=docker` and a Docker daemon restart; do not restart a shared daemon with unrelated workloads. Do not replace the VM's driver blindly.

## 3. Create private live configuration

```bash
cd ~/cadence
python3 tools/vast_env.py
```

This exclusively creates root `.env` with permissions `0600` and three independent generated credentials. It never overwrites existing configuration or copies a provider key from the shell. Using a protected editor or secret provisioner, set **GEMINI_API_KEY** and **VOICE_GPU_HOURLY_USD** to the selected offer's actual running compute plus allocated-disk rate. Retrieve the generated operator token privately for the browser sign-in. Do not print or paste the file into chat/logs, pass credentials on command lines, or run `source .env`.

Define this command array in each new Bash session:

```bash
cadence_compose=(docker compose -f compose.yaml -f deploy/vast-ai/compose.yaml --profile live)
"${cadence_compose[@]}" config --quiet
```

Missing credentials/rate make configuration validation fail. The override enforces live mode, the localhost origins, disabled telephony and disabled automatic decision adaptation. It preserves root Compose's loopback app port, internal-only worker, named volumes, non-root container users and one-process application command. Avoid `config` without `--quiet`, which can display resolved secrets. Root `.env` is also used for interpolation; do not export conflicting credential values in the SSH shell.

## 4. Build, validate GPU access and warm models

These commands are for the authorized VM, not local preparation:

```bash
"${cadence_compose[@]}" build
docker run --rm --pull=never --network none --gpus all --entrypoint python cadence-speech \
  -c 'import torch; assert torch.cuda.is_available(); print(torch.cuda.get_device_name(0)); print(torch.version.cuda)'
"${cadence_compose[@]}" up -d --wait --wait-timeout 1800
"${cadence_compose[@]}" ps
"${cadence_compose[@]}" logs --tail 80 speech
```

The GPU check runs only the built image and does not download models or contact providers. Startup then downloads pinned model weights to the persistent cache and warms Whisper/Chatterbox. That consumes rented GPU time and bandwidth. The app waits for worker health; a failed warm-up is a blocker. Do not claim readiness from an image build alone. Container health still does not prove paid-provider access. If the pinned stock conditioning is unavailable, stop and provision an authorized fixed reference voice using a deliberate worker-only read-only mount; caller audio must not choose voices or paths.

## 5. Explicit runtime proof before browser acceptance

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) if absent (the images use uv 0.13.9), then `uv sync --locked` installs the host-side Python 3.12 proof environment. Do not install worker requirements into it. Transfer a permitted 0.5–30 second mono PCM16 16 kHz English WAV separately from the source bundle. Keep it outside version control.

Only after authorization to transmit that recording and use the configured provider:

```bash
proof_compose=(docker compose -f compose.yaml -f deploy/vast-ai/compose.yaml -f compose.proof.yaml --profile live)
"${proof_compose[@]}" up -d --wait --wait-timeout 1800
uv sync --locked
.venv/bin/python tools/runtime_proof.py \
  --wav /absolute/path/caller.wav \
  --worker http://127.0.0.1:8001 \
  --output evidence/runtime-proof.json \
  --reply-output evidence/reply.wav
# Remove the temporary worker host port after the proof; this can recreate speech.
"${cadence_compose[@]}" up -d --wait --wait-timeout 1800
```

Keep a failing report as failure evidence and resolve the failing stage. Do not silently substitute model IDs or synthesize success. Listen to `evidence/reply.wav`; only then proceed to the browser gates in [docs/acceptance.md](../../docs/acceptance.md).

## 6. Private browser access

On the local computer, use the real SSH connection details:

```bash
ssh -N -p SSH_PORT -o ExitOnForwardFailure=yes \
  -L 127.0.0.1:8000:127.0.0.1:8000 SSH_USER@SSH_HOST
```

Open **http://localhost:8000**, sign in with the VM's operator token, use headphones, and start microphone capture explicitly. The browser's localhost origin supports microphone access while the SSH tunnel protects transit. Keep local port 8000 free. Do not start a second local application process. Do not expose worker port 8001 publicly or broaden allowed origins to `*`.

Run listening/interruption/callback checks and then the 30-minute resilience pass. Record configuration, device/model revisions, session exports, raw timing observations and listening notes in `docs/verification.md` and ignored evidence storage. Acknowledgment timings remain upper-bound proxies, not exact acoustic measurements. Use approved business data before involving actual customers; the bundled Northstar business is fictional.

## 7. Stop after the test window

End the active session, securely copy the intended evidence off the VM, then:

```bash
"${cadence_compose[@]}" stop
```

This stops containers while preserving the database and model volumes. It **does not stop Vast billing for the VM**. Stop the rented instance in Vast as well, within the approved test window; storage continues billing while stopped. Removing a rental/volume and its data requires a separate deliberate decision. Do not run `down -v` as routine cleanup. [Vast pricing](https://docs.vast.ai/guides/instances/pricing)

Do not enable Twilio, purchase a number or place calls during this deployment stage. Public HTTPS requires an actual domain plus review of Vast's mapped HTTP/HTTPS ports before applying the existing `deploy/Caddyfile`; ordinary DNS to the host alone does not establish that routing.
