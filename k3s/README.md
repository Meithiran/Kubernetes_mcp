# K3s Deployment Guide

This directory contains optimized Kubernetes manifests for **K3s**, which is a lightweight distribution of Kubernetes.

## Key Changes for K3s:
- **Ingress**: Configured to use `traefik` (built-in with K3s) instead of Nginx.
- **Storage**: Uses `local-path` storage class for Persistent Volumes (automatic in K3s).
- **Resources**: Reduced replicas and resource limits for a more lightweight setup.

## How to Deploy:

1. **Install K3s** (if not already installed):
   ```bash
   curl -sfL https://get.k3s.io | sh -
   ```

2. **Apply Manifests**:
   ```bash
   kubectl apply -f infrastructure.yaml
   kubectl apply -f backend.yaml
   ```

3. **Verify**:
   ```bash
   kubectl get pods -n chatbot
   ```

## Note:
Update the `chatbot-secrets` in `infrastructure.yaml` with your actual API keys and database credentials before applying.
