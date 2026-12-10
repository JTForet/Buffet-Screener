# Buffett Screener website: setup in 6 steps

This runs your Buffett screener automatically every weekday after the stock market closes
and shows the results on a web page. It costs nothing. You only do this setup once.

## What's in this folder
- `buffett_screener.py` – the screener (same logic you already run in Colab)
- `run_daily.py` – runs it each day and saves the results for the web page
- `requirements.txt` – the list of tools it needs
- `workflow_daily.yml` – the schedule (you'll paste this into GitHub in step 3)
- `docs/index.html` – the web page
- `docs/data/` – where each day's results are saved (empty at the start)

## Setup

**1. Make a free GitHub account** at github.com, then click **New repository**.
Name it `buffett-screener`. Choose **Public** (free web pages need a public repository; see the privacy note below).
Tick "Add a README file", then click **Create repository**.

**2. Upload the files.** In your new repository click **Add file > Upload files**.
Drag in `buffett_screener.py`, `run_daily.py`, `requirements.txt`, and the whole `docs` folder.
Click **Commit changes**.

**3. Add the schedule.** Click **Add file > Create new file**. In the name box type exactly:
`.github/workflows/daily.yml`
(typing the slashes creates the folders). Open `workflow_daily.yml` from this folder, copy everything,
paste it into the big box, and click **Commit changes**.

**4. Add your SEC contact line.** The SEC requires a name and email on data requests.
Go to **Settings > Secrets and variables > Actions > New repository secret**.
Name: `SEC_USER_AGENT`   Value: `Your Name youremail@example.com`
(This keeps your email out of the public code.)

**5. Allow the job to save results.** Go to **Settings > Actions > General**, scroll to
**Workflow permissions**, choose **Read and write permissions**, and click **Save**.

**6. Turn on the web page and do the first run.**
- **Settings > Pages**: under "Build and deployment" choose **Deploy from a branch**, branch `main`, folder `/docs`, then **Save**.
- Click the **Actions** tab, choose **Daily screen** on the left, then **Run workflow**.
  The first run takes about 20-40 minutes because it downloads ten years of filings. Later runs are much faster.
- Your page will be at `https://YOUR-USERNAME.github.io/buffett-screener/`.

## Good to know
- **If a run fails**, the page keeps showing the last good results. Open the failed run in the Actions tab and send me what it says.
- **Price data comes from Yahoo Finance's unofficial feed.** It can fail from GitHub's servers. If every run fails at the price step, tell me and I'll switch the data source.
- **Privacy:** a public repository means anyone with the link can see your code, your daily results and your history. Your email stays hidden (step 4).
- **To keep a record from before today**, upload your `buffett_screen_2026-12-04.csv` file into `docs/data/`. The page then counts "In BUY ZONE since" from that date.
- Educational tool, not investment advice.
