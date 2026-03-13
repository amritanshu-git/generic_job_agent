# Guide: Run the applicator and upload resume via the agent

The agent fills the job form (name, email, phone, etc.) and **uploads your resume** when it sees a resume/CV file field. **Portal:** Scraper and applicator are portal-based. The **Portal** column in the Applicator tab shows the detected portal (e.g. **Ashby** for ashbyhq URLs). Only **Ashby** is supported for the bot right now; other portals are shown as Generic and are not processed when you run the applicator. Follow these steps in order.

---

## 1. One-time setup

- **Profile Settings** tab: Create an **Applicant** (name, email, phone, LinkedIn, GitHub). Add a **Job Profile** (e.g. "FullStack_AI") and paste or generate resume text. Save.
- **Application info** (same tab): Add default answers for fields you’re often asked (e.g. "Salary expectations" → "Market rate", "Work authorization" → "Authorized to work in US"). The agent uses these when the form asks.
- **Resume PDF (for upload):**  
  - Either upload a **Master Resume** in Profile Settings (saved as `data/resumes/<id>_master.pdf`), or  
  - Ensure the profile has resume text so the app can generate a PDF when needed.  
  The agent will upload the **Original**, **Tailored**, or **Enhanced** PDF depending on what you chose for "Apply with" (see step 4).

---

## 2. Add a job

- **Scraper** tab: Paste a job URL (e.g. Ashby, company career page) and click **Start AI Ingestion**, or add the job some other way.
- The job appears in the **Applicator** tab with status **Pending**.

---

## 3. Assign profile and tailor (Applicator tab)

- For the job row, pick the **Profile** (e.g. "Your Name - FullStack_AI") and click **Proceed**. Status becomes **Tailoring**.
- Optionally **Tailor** or **Enhance** the resume for this job. Choose **Apply with**: Original / Tailored / Enhanced.
- Click **Approve for Bot**. Status becomes **Queued**.

---

## 4. Start Edge for the bot (required every time)

1. **Close all Edge windows** (and in Task Manager end any "Microsoft Edge" / msedge.exe if needed).
2. Double‑click **`start_edge_for_bot.bat`** in the project folder.
3. Wait until the **Edge window is fully open** (about 5 seconds). Leave it open.

---

## 5. Run the applicator

- Either double‑click **`run_both.bat`** and use the **Applicator Bot** window, or in a terminal:
  ```bash
  cd path\to\generic_job_agent
  .\venv\Scripts\activate
  python run_applicator.py
  ```
- The script connects to the Edge you started, opens the job URL, and the **agent**:
  - **Types** into fields (name, email, phone, etc.) and uses your **Application info** defaults when the form asks (e.g. salary, work authorization).
  - **Uploads your resume** when it finds a resume/CV file input: it uses the PDF for the version you chose (Original / Tailored / Enhanced).
  - **Clicks** buttons/links, **scrolls** if needed, then **submits** the form when done.
- You can watch in the Edge window. When it’s done, the job status in the app becomes **Success** or **Failed** (with a **Failure reason** you can expand).

---

## 6. If it fails

- In the **Applicator** tab, open **"Failure reason"** for the job.
- If it says a field is missing (e.g. "Needs info: Salary expectations"), add that in **Profile Settings → Application info**, then click **Retry** on the job and run the applicator again.
- If the reason is "Edge not ready", repeat step 4 (close all Edge → run `start_edge_for_bot.bat` → wait) then run the applicator again.

---

## Resume upload summary

- The agent **does** upload the resume: when the LLM sees a file input for resume/CV, it returns **UPLOAD** and the script calls `page.set_input_files()` with the correct PDF (Original from profile/master, or generated Tailored/Enhanced).
- Make sure you have either a saved PDF (Master Resume or profile PDF) or resume text so a PDF can be generated. Choose **Apply with** (Original / Tailored / Enhanced) before **Approve for Bot** so the right version is used for upload.
