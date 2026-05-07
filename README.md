# AI Chatbot with MCP Tools — Production System

> AI-powered chatbot with Kubernetes management capabilities via a custom MCP (Model Context Protocol) tools layer. Built with FastAPI, Next.js, and deployed on Kubernetes.

---

## Architecture Overview

```
User (Mobile/Web Browser)
        │
        ▼
┌─────────────────┐     ┌──────────────────────────────────┐
│  Next.js UI     │────▶│  FastAPI Backend                 │
│  (Vercel/K8s)   │     │  ┌──────────────────────────┐    │
└─────────────────┘     │  │  JWT Auth Middleware      │    │
                        │  │  Rate Limit Middleware    │    │
                        │  └──────────────────────────┘    │
                        │           │                       │
                        │  ┌────────▼───────────────┐      │
                        │  │   Chat API Router      │      │
                        │  └────────┬───────────────┘      │
                        │           │                       │
                        │  ┌────────▼───────────────┐      │
                        │  │   Nova Pro LLM Client  │      │
                        │  │   (Tool-Calling Loop)  │      │
                        │  └────────┬───────────────┘      │
                        │           │                       │
                        │  ┌────────▼───────────────┐      │
                        │  │   MCP Tool Registry    │      │
                        │  │   k8s_deploy           │      │
                        │  │   k8s_pod_status       │      │
                        │  │   k8s_fetch_logs       │      │
                        │  │   k8s_scale            │      │
                        │  │   k8s_list_deployments │      │
                        │  └────────┬───────────────┘      │
                        │           │                       │
                        └───────────┼───────────────────────┘
                                    │
                    ┌───────────────┼───────────────────┐
                    ▼               ▼                   ▼
              ┌──────────┐  ┌──────────────┐  ┌──────────────┐
              │  MySQL   │  │    Redis     │  │  Kubernetes  │
              │  (Data)  │  │  (Sessions) │  │  (Managed)   │
              └──────────┘  └──────────────┘  └──────────────┘
```

---

## Project Structure

```
ai-chatbot/
├── backend/
│   ├── app/
│   │   ├── main.py                    # FastAPI app entry point
│   │   ├── api/v1/
│   │   │   ├── auth.py                # JWT auth endpoints
│   │   │   ├── chat.py                # Chat send/history endpoints
│   │   │   ├── tools.py               # MCP tool listing
│   │   │   └── router.py              # Route aggregator
│   │   ├── core/
│   │   │   ├── config.py              # Pydantic settings
│   │   │   └── logging.py             # Structured logging
│   │   ├── db/session.py              # Async SQLAlchemy
│   │   ├── llm/nova_client.py         # Nova Pro API + tool-calling loop
│   │   ├── mcp/
│   │   │   ├── registry.py            # MCP Tool Registry (core)
│   │   │   └── tools/
│   │   │       └── kubernetes_tools.py # All K8s tool implementations
│   │   ├── middleware/
│   │   │   ├── rate_limit.py
│   │   │   └── request_id.py
│   │   └── models/models.py           # SQLAlchemy DB models
│   ├── requirements.txt
│   ├── Dockerfile
│   └── .env.example
├── frontend/
│   └── src/app/
│       ├── page.js                    # Main chat UI (Next.js)
│       └── page.module.css            # Mobile-first styles
├── k8s/
│   └── base/
│       ├── backend.yaml               # Deployment + HPA
│       └── infrastructure.yaml        # NS, RBAC, Ingress, MySQL, Redis
├── docker-compose.yml                 # Local dev setup
└── docs/
    └── postman_collection.json        # API testing collection
```

---

## Quick Start (Local Development)

### 1. Prerequisites
```bash
# Required
- Docker + Docker Compose
- Node.js 20+
- Python 3.12+
- kubectl (for K8s tool testing)
```

### 2. Backend Setup
```bash
cd backend
cp .env.example .env
# Edit .env with your NOVA_API_KEY and other secrets

python -m venv venv
source venv/bin/activate       # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

### 3. Start with Docker Compose
```bash
# From project root
docker compose up -d mysql redis

# Start backend (dev mode with hot reload)
cd backend
uvicorn app.main:app --reload --port 8000

# Start frontend
cd frontend
npm install
npm run dev
```

### 4. Access
- UI: http://localhost:3000
- API Docs: http://localhost:8000/api/docs
- Health: http://localhost:8000/health

---

## Adding a New MCP Tool

Create a new function in `backend/app/mcp/tools/` and decorate it:

```python
from app.mcp.registry import ToolParameter, tool_registry

@tool_registry.register(
    name="my_custom_tool",
    description="Describe what this tool does so the LLM knows when to use it",
    category="custom",
    parameters=[
        ToolParameter(
            name="input_data",
            type="string",
            description="The input for the tool",
            required=True,
        ),
    ],
)
async def my_custom_tool(input_data: str) -> dict:
    # Your tool logic here
    result = do_something(input_data)
    return {"status": "success", "result": result}
```

The tool is **auto-discovered** at startup — no registration needed beyond the decorator.

---

## MCP Tool-Calling Flow

```
User: "Deploy backend to Kubernetes"
          │
          ▼
   Nova Pro LLM receives message + tool schemas
          │
          ▼ (LLM decides: need k8s_deploy tool)
   LLM returns: tool_call { name: "k8s_deploy", args: {...} }
          │
          ▼
   Tool Registry executes: k8s_deploy(app_name, image, ...)
          │
          ▼
   Result sent back to LLM as tool_result
          │
          ▼
   LLM generates human-readable response
          │
          ▼
   User sees: "✅ Deployed 'backend' with image nginx:latest..."
```

---

## Kubernetes Deployment

### 1. Build and Push Images
```bash
# Backend
docker build -t your-registry/chatbot-backend:v1.0.0 ./backend
docker push your-registry/chatbot-backend:v1.0.0

# Frontend
docker build -t your-registry/chatbot-frontend:v1.0.0 ./frontend
docker push your-registry/chatbot-frontend:v1.0.0
```

### 2. Update Image References
Edit `k8s/base/backend.yaml`:
```yaml
image: your-registry/chatbot-backend:v1.0.0
```

### 3. Configure Secrets
```bash
# Create namespace first
kubectl apply -f k8s/base/infrastructure.yaml

# Update the secret values (don't commit real secrets!)
kubectl edit secret chatbot-secrets -n chatbot
```

### 4. Deploy
```bash
kubectl apply -f k8s/base/
kubectl get pods -n chatbot
kubectl get ingress -n chatbot
```

### 5. Verify
```bash
kubectl logs -f deployment/chatbot-backend -n chatbot
kubectl get hpa -n chatbot
```

---

## API Quick Reference

| Method | Path | Description |
|--------|------|-------------|
| POST | /api/v1/auth/register | Register new user |
| POST | /api/v1/auth/login | Get JWT tokens |
| GET | /api/v1/auth/me | Current user info |
| POST | /api/v1/chat/send | Send message (with tool calling) |
| POST | /api/v1/chat/stream | Stream response (SSE) |
| GET | /api/v1/chat/sessions | List user's sessions |
| GET | /api/v1/chat/sessions/{id} | Get session history |
| GET | /api/v1/tools/ | List all MCP tools |
| GET | /api/v1/tools/{name} | Tool details |
| GET | /health | Health check |

---

## Security Checklist

- [ ] Change all default secrets in `.env`
- [ ] Use Kubernetes Secrets or External Secrets Operator (not plaintext YAML)
- [ ] Enable TLS via cert-manager on Ingress
- [ ] Set `DEBUG=false` in production
- [ ] Restrict CORS to your actual domain
- [ ] Review RBAC permissions (least privilege)
- [ ] Set `requires_confirmation=True` on destructive tools
- [ ] Enable audit logging for all tool executions
- [ ] Use a managed database (not in-cluster MySQL) for production

---

## Postman Testing

1. Import `docs/postman_collection.json` into Postman
2. Set collection variable `base_url` to your API URL
3. Run **Login** request → token is auto-saved
4. Run any chat request and observe `tools_used` in the response

---

## Scaling Notes

- Backend scales horizontally via HPA (CPU/memory triggers)
- Redis handles session state across multiple backend instances
- For high traffic: replace in-memory rate limiter with Redis-based one
- Database connection pooling is pre-configured
- Use PodDisruptionBudget for zero-downtime deployments