# Chromium extensions

Install either extension or both. Each has independent settings in your browser profile.

| Extension | Unpacked directory | Default trusted workbench |
| --- | --- | --- |
| Qualifier | `tracker/browser_capture` | `http://127.0.0.1:8732` |
| Review & Prefill | `tracker/apply_extension` | `http://127.0.0.1:8732` and `http://127.0.0.1:8731` |

## Install and configure

1. Use the directory above or extract the ZIP downloaded from the qualification page or saved application. Keep the extracted folder.
2. Open `chrome://extensions` or `edge://extensions`, enable **Developer mode**, choose **Load unpacked** and select the folder containing `manifest.json`. Pin the extension. To update, replace the files in that folder and click **Reload** on its extension card.
3. For a different workbench, right-click the extension and choose **Options**. Review & Prefill also has **Workbench settings** in its popup. Enter your trusted origin, e.g. `https://jobs.example.org:8443` or `http://localhost:8732`. Use HTTPS except for HTTP on `localhost` or `127.0.0.1`. Omit login details, paths, query strings and fragments. The workbench must serve its normal routes at the site root.
4. Choose **Save** and approve Qualifier’s site access if prompted. Repeat for the other extension if installed. A saved origin replaces all defaults. **Restore defaults** reverses that change. Either action clears staged data. Sign in to JobSearch and reload the workbench tab.

Qualifier needs ongoing access to the workbench host to deliver a posting in a newly opened tab. Chromium grants site access across ports; the extension checks the configured origin, including port, and the exact qualification path before delivery. Its local `http://127.0.0.1` permission is built in. It requests optional access for the chosen host, not every HTTPS site. If access is denied, the previous setting remains. If capture opens Options or the qualification page says **Not detected**, check the scheme and port, allow site access for the workbench in extension details, save again and refresh.

## Use

- **Qualifier:** Open an individual SEEK Australia (Qualifier 1.2.0+) or LinkedIn job, expand its description and click Qualifier. Check the preview before importing. If details are missing, select the description and retry. For SEEK search results, use **Open job** if the selected ad cannot be identified safely. Captured text is held in browser session storage for a one-use handoff valid for ten minutes.
- **Review & Prefill:** Save the draft with a verified destination. On the saved application page, click the extension, choose whether to include confirmed answers and stage the packet. Keep that tab open. Within ten minutes, click the extension on the employer form and verify the job and fields. Only use permitted forms. Filling can trigger autosave and attachments may upload immediately. Check the result and submit manually. Re-stage after edits. Review & Prefill uses click-granted tab access; it needs no permanent employer host permissions.

## Browser checks

With Playwright and its Chromium installed, run from the repository root:

```sh
export CHROME_PATH=$(node -p "require('playwright').chromium.executablePath()")
node tests/capture.cjs
node tests/popup.cjs
```

The checks use disposable profiles and intercepted fixtures. `python manage.py test tracker.test_extensions` checks the downloadable ZIPs against the unpacked files.
