# Update of 2026-12-28: forward earnings and 1, 2 and 5 year price changes on the Buffett tab

Where each file goes in your repository
- index.html  -> inside the "docs" folder (replaces the old one)
- run_daily.py -> top level (replaces the old one)
- extras.py    -> top level (replaces the old one)

Steps
1. Unzip this file. Open your repository on github.com.
2. Top level: Add file > Upload files. Drag in run_daily.py and extras.py. Commit changes.
3. Open the "docs" folder: Add file > Upload files (the address must end in /upload/main/docs). Drag in index.html. Commit changes.
4. Actions tab > Daily screen > Run workflow. Wait for both boxes to turn green (the Buffett box takes a few minutes longer now).
5. Reload your site with Ctrl+Shift+R (Cmd+Shift+R on a Mac). The bottom of the page should say "Page version: 2026-12-28".

The new columns stay as dashes until step 4 has finished, because the numbers are saved by the daily run.
