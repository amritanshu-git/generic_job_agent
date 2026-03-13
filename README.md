# Generic Job Applicant

Streamlit app for job scraping (Indeed), resume tailoring, and an **Applicator** bot that fills application forms using Playwright + LLM.

## Setup

1. **Clone and install**
   ```bash
   pip install -r requirements.txt
   ```

2. **Environment**
   - Copy `.env.example` to `.env`
   - In `.env`, set `OPENAI_API_KEY` to your OpenAI API key (required for resume parsing and the applicator)

3. **Run the app**
   ```bash
   streamlit run app.py
   ```

4. **Applicator (auto-fill job forms)**  
   See `APPLICATOR_GUIDE.md`. Use `apply_to_jobs.bat` (Windows) to start Edge with remote debugging, then run the applicator.

## Security

- Never commit `.env`. See `SECURITY.md` for how we keep the repo safe to make public.
