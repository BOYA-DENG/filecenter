# Filecenter v0.1

Filecenter is a Windows desktop workbench for editing PDFs and images and converting documents locally. The desktop interface is in Simplified Chinese.

## What you can do

- **Edit and assemble PDFs.** Select text and toggle bold with the toolbar or `Ctrl+B`, add underline and strikeout annotations, switch between continuous and single-page reading, add text boxes and watermarks, password-protect an export, and drag pages from a reference document into a working PDF. Insert blank pages, delete pages, and stage working copies for later export.
- **Edit PDF images and photos.** Work with embedded images when the PDF exposes them as image objects. Image tools include mosaic, compression, page-image export, and scan cleanup. Flattened page artwork may require editing the page as an image.
- **Correct OCR.** With a local MinerU installation, recognize text in photos or scanned PDFs, review its position on the page, correct it, and export a new file. Corrections use a text layer and local overlays. Handwritten signatures, stamps, logos, and complex backgrounds are outside the correction workflow.
- **Convert documents.** Use the desktop conversion panel or run `python filecenter.py --help` for the command-line options. Available formats depend on the engines installed on your machine.

## Run from source

Use Windows with 64-bit Python 3.13 and Git. From PowerShell:

```powershell
git clone https://github.com/BOYA-DENG/filecenter.git
Set-Location filecenter
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -B studio_v5\studio.pyw
```

The default branch includes current fixes. The `v0.1` tag identifies the initial source snapshot. The repository includes no installer, model weights, working documents, or third-party binaries. Use the in-app help for the [Chinese user guide](studio_v5/manual.html).

### Optional engines

- **MinerU OCR.** Use a separate environment with the [MinerU 4.0.12 CLI](https://github.com/opendatalab/MinerU/tree/b7f3dd0c5f6e6d66a298239ffd02b328b873918e) and download the basic-tier models using `mineru-models-download --tier basic --source modelscope`. Put `mineru-kit.exe` on `PATH`, or set `$env:FILECENTER_MINERU` to its full path before starting Filecenter.
- **Other offline image and translation models.** The legacy optional tools look for assets under `studio_v5/models/`. Check the application's runtime diagnostics for the expected filenames. These features also require the applicable Python inference runtime.
- **Format conversion.** Some conversions need a separate `pdf2djvu`, the `imageio-ffmpeg` package, Microsoft Office, or another external engine. The conversion panel can check which tools are available.

The packaging scripts and PyInstaller specifications are legacy build references. The supported v0.1 path is the Windows source setup above.

The desktop workbench keeps drafts and preferences under `%LOCALAPPDATA%\FileCenterStudio`. Use **Save As** or the export actions to produce a separate output file. Git tracks source versions. Export important document revisions separately.

## Verify and return to v0.1

```powershell
.\.venv\Scripts\python.exe -B filecenter.py --version
.\.venv\Scripts\python.exe -B studio_v5\studio.pyw --smoke
```

To inspect or run the release in a separate working tree while keeping your current changes:

```powershell
git worktree add --detach ../filecenter-v0.1 v0.1
```

For an already published change that you want to undo on `main`, use `git revert <commit>` to record the reversal without rewriting history.

## License

Filecenter source uses the [MIT license](LICENSE). Dependencies and models retain their own licenses. [PyMuPDF](https://artifex.com/licensing) is dual-licensed under AGPL and commercial terms. Review the applicable terms before distributing an application that bundles PyMuPDF or deploying one commercially. [MinerU](https://github.com/opendatalab/MinerU) and its selected models have separate terms. Check the license for the exact version and weights you plan to use or redistribute. PySide6 also has separate Qt licensing terms.
