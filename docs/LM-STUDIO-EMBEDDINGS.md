# LM Studio / Qwen3-14B — external model host

BountyPilot itself runs in Kali Linux. LM Studio is an optional **external model host** and may run on the Windows machine hosting the Kali VirtualBox VM.

## Required model

```text
qwen/qwen3-14b
```

## Network path

From Kali, the LM Studio endpoint must be reachable at the Windows host's VirtualBox-reachable address.

Example:

```dotenv
LOCAL_MODELS_ENABLED=true
LM_STUDIO_BASE_URL=http://10.0.0.1:1234/v1
LOCAL_MODEL_URL=http://10.0.0.1:1234/v1/chat/completions
LOCAL_MODEL=qwen/qwen3-14b
```

Test from Kali:

```bash
curl http://10.0.0.1:1234/v1/models
```

`127.0.0.1` inside Kali refers to Kali itself, so it should not be used for a Windows-hosted LM Studio server.

## Role

Qwen3-14B is the **WORKER**. It receives bounded Work Packages from BountyPilot, executes/inspects them through the available Kali environment, and returns structured results and evidence references.

Model Router remains the **MASTER**. BountyPilot remains authoritative.
