# AutoApply — Cross-Device Job Application & Resume Automation

AutoApply gives you a single web app link you can open on your **laptop, tablet, or phone** to tailor resumes, queue job links, fill Workday & career portals, and auto-submit applications.

## Features

- **Cloud-Ready & Multi-Device (PWA + Mobile UI)**: Responsive mobile navigation, master-detail inspector, iOS/Android "Add to Home Screen", and scannable QR code in **Open on Phone**.
- **Remote PIN Protection**: Set `AUTOAPPLY_ACCESS_PIN` (or configure in Settings) to protect your deployed URL with salted PIN auth & signed `HttpOnly` cookies.
- **Interactive Remote Browser Control**: When deployed on a cloud server and a portal pauses for login or human verification, view and tap/type directly on the paused browser viewport from your laptop or phone, then click **Resume Automation**.
- **Workday & Career Portal Automation**: Supports Workday (`myworkdayjobs.com`) multi-step flows, Greenhouse, Lever, Ashby, SmartRecruiters, iCIMS, and custom career portals.
- **Auto Resume Updater**: Analyzes each job description, scores ATS keyword match, tailors your summary/skills/bullet emphasis strictly from your **Master Profile**, and exports both **PDF** and **DOCX**.

---

## Option 1: Deploy to Get a Permanent Link (Laptop & Mobile Anywhere)

All cloud deployment files are included: [Dockerfile](Dockerfile), [docker-compose.yml](docker-compose.yml), [render.yaml](render.yaml), and [railway.toml](railway.toml).

### A. Deploy on Render (Free Tier Blueprint + Permanent Cloud DB)
1. Push this repository to GitHub (`Ompatil004/applyPro`).
2. In Render, choose **New → Blueprint** and select this repo ([render.yaml](render.yaml) uses `plan: free`, `AUTOAPPLY_CLOUD_MODE=true`, `AUTOAPPLY_DATA_DIR=/tmp/autoapply_data`, generates a persistent `AUTOAPPLY_SESSION_SECRET`, and prompts you for `AUTOAPPLY_ACCESS_PIN`).
3. **Make your profile, Q&A bank, settings, and job history save permanently for $0/mo** by adding **one** of these free database connection strings under Render → **Environment**:
   - **MongoDB Atlas (`MONGODB_URI`)**: Create a free M0 cluster, allow Network Access `0.0.0.0/0` (for Render's dynamic IPs), and paste your `mongodb+srv://...` connection string as `MONGODB_URI`.
   - **Supabase PostgreSQL (`DATABASE_URL`)**: Open Supabase → **Connect** → select **Session Pooler** (IPv4-compatible `...pooler.supabase.com:5432` — do not use the IPv6-only Direct URL on Render Free) and paste it as `DATABASE_URL`.
4. Once live, open your `https://<your-app>.onrender.com` link on your laptop or phone, unlock with your PIN, and click **Open on Phone** for the QR code.

### B. Deploy on Railway / Any Docker Host / VPS
```bash
git clone <your-repo-url> autoapply
cd autoapply
AUTOAPPLY_ACCESS_PIN=4829 docker compose up -d --build
```
Place Caddy, Nginx, or Cloudflare Tunnel in front of port `8000` for HTTPS (`https://apply.yourdomain.com`). Persist `/data` so your Master Profile, tailored resumes, and Workday login cookies survive restarts.

### C. Instant Temporary Public Link From Your Windows PC (Cloudflare Tunnel)
If you want an instant `https://...trycloudflare.com` link without paying for cloud hosting while your PC is on:
1. Enable a PIN in **Q&A & Settings** first.
2. Run `.\start.ps1` in one terminal.
3. In another terminal, run `cloudflared tunnel --url http://127.0.0.1:8000` and open the generated `https://...trycloudflare.com` link on your laptop or phone.

---

## Option 2: Run Locally on Windows (Host PC + Wi-Fi Phone Access)

```powershell
cd d:\autoapply
.\start.ps1
```

This binds `0.0.0.0:8000` (`http://127.0.0.1:8000` on your PC, plus your Wi-Fi/Tailscale IP for your phone). Use `.\start.ps1 -LocalOnly` to restrict to `127.0.0.1`.

## Running Tests

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```
