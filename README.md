<p align="center"><img src="studio/icon.png" width="112" alt="Essay Builder logo"></p>

<h1 align="center">Essay Builder</h1>

<p align="center"><b>Write your essay on real pages. Get a perfect PDF. Free.</b></p>

Formatting an essay in Word is pain. Here you just write, and the cover, contents, page numbers, citations and word count (counted the IB way) sort themselves out.

There's a template for pretty much everything: EE, TOK, CAS, every IA, language tasks. Each one comes with a checklist from the IB criteria.

## Get it

**Windows:** grab `EssayBuilder-Setup.exe` from [Releases](../../releases) and run it. If Windows warns you, press **More info**, then **Run anyway** (the app just isn't signed yet). It updates itself after that.

**Mac / Linux:** paste this in Terminal:

```
curl -fsSL https://raw.githubusercontent.com/VNyMay/EssayBuilder/main/install.sh | bash
```

## Quick tips

- Type **/** or press **Add** for tables, charts, equations and footnotes.
- Type **@** to cite a source.
- Press **Check** before you hand it in.
- Keep your essays in OneDrive or Google Drive and they're backed up for free.
- Stuck? Upload `AI Prompt.txt` to any AI chat and just ask.

<details>
<summary>Other ways to run it</summary>

- From a downloaded copy: `bash install.sh`
- Docker: `docker compose up -d`, then open http://localhost:8787
- By hand: Python 3.10+, Node.js 18+ and Chrome, then `python3 studio/serve.py`
</details>

<sub>Free code signing on Windows provided by [SignPath.io](https://about.signpath.io/), certificate by [SignPath Foundation](https://signpath.org/) ([policy](CODE_SIGNING_POLICY.md)). MIT licence, see [LICENSE](LICENSE) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).</sub>
