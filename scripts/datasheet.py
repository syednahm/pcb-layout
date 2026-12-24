"""Find the pages of a datasheet that say how to lay the part out, and draw them. pcb datasheet FILE.pdf [-o FOLDER]

Prints each page's layout sentences and writes the pages as pictures, because the recommended copper is usually only in
a figure. Works on a file already downloaded, and needs poppler (pdftotext, pdftoppm). A scanned PDF has no text to find.
"""
import argparse
import re
import subprocess
from pathlib import Path

HEAD = re.compile(r"(?im)^\s*(?:\d+(?:\.\d+)*\s+)?.{0,40}\b(layout (guidelines?|examples?|considerations?|recommendations?)|"
                  r"pcb layout|board layout|recommended (land|footprint|pcb)|land pattern|power supply recommendations|"
                  r"grounding|thermal (considerations|information|vias?))\b.{0,40}$")
SAY = re.compile(r"(?i)\b(as close as possible|close to|adjacent|minimi[sz]e|short(est)?|wide|kelvin|vias?|ground plane|keep.?out|"
                 r"trace|copper|loop|same (side|layer)|solder mask|thermal pad)\b")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("-o", "--output", type=Path, help="folder for the pictures, default beside the PDF")
    parser.add_argument("--pages", type=int, default=8, help="how many of the best pages to draw")
    args = parser.parse_args()
    pages = subprocess.run(["pdftotext", "-layout", args.pdf, "-"], capture_output=True, text=True, check=True).stdout.split("\f")
    if sum(map(len, pages)) < 500:
        raise SystemExit("This PDF has no text. Open its pages as pictures.")
    scores = []
    for n, text in enumerate(pages, 1):
        if len(re.findall(r"\.{5,}", text)) > 5:
            continue  # contents page
        heads = [m.group().strip() for m in HEAD.finditer(text)]
        says = [" ".join(s.split()) for s in re.split(r"(?<=[.:])\s+|\n\s*(?=\d+\.|•)", text) if len(SAY.findall(s)) >= 2]
        if heads:
            scores.append((len(heads) * 3 + len(says), n, heads, says))
    drawn = {n for _, n, *_ in scores}
    for _, n, heads, _ in list(scores):  # the figures often run on over the next two pages
        if re.search(r"(?i)layout example|example layout", " ".join(heads)):
            scores += [(9, m, ["layout figures, continued"], []) for m in (n + 1, n + 2) if m <= len(pages) and m not in drawn]
    best = sorted(sorted(scores, reverse=True)[:args.pages], key=lambda s: s[1])
    if not best:  # short datasheets give the advice in the pin or application text
        advice = re.compile(r"(?i)(close|near|short|minimi[sz]|wide|ground plane|as possible).{0,160}(pin|trace|wir|copper|capacitor|pcb|board|layout)|"
                            r"(pcb|layout|wiring|capacitor|crystal).{0,160}(close|near|short|minimi[sz]|wide|as possible)")
        for n, text in enumerate(pages, 1):
            says = [" ".join(s.split()) for s in re.split(r"(?<=[.;])\s+|\n\s*\n", text)]
            if says := [s for s in says if advice.search(s) and len(s) > 25]:
                scores.append((len(says), n, ["no layout section, advice in the text"], says))
        best = sorted(sorted(scores, reverse=True)[:args.pages], key=lambda s: s[1])
    if not best:
        raise SystemExit("Nothing about layout found. Look at the application figures, then the maker's evaluation board.")
    out = args.output or args.pdf.with_suffix("")
    out.mkdir(parents=True, exist_ok=True)
    for _, n, heads, says in best:
        subprocess.run(["pdftoppm", "-r", "110", "-f", str(n), "-l", str(n), "-singlefile", "-png", args.pdf, out / f"page-{n}"], check=True)
        print(f"== page {n}: {' / '.join(dict.fromkeys(heads))}\n   {out / f'page-{n}.png'}")
        print("\n".join(f"   - {s[:400]}" for s in says[:14]))


if __name__ == "__main__":
    main()
