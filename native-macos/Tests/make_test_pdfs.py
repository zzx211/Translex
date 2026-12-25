"""Generate real multi-page academic PDF fixtures for native E2E tests."""
import sys
from pathlib import Path
import pymupdf

out_dir = Path(sys.argv[1])
out_dir.mkdir(parents=True, exist_ok=True)


def build(name: str, title: str, pages: int):
    doc = pymupdf.open()
    for p in range(pages):
        page = doc.new_page(width=612, height=792)
        page.insert_text((54, 60), f"{title} - Section {p+1}" if p == 0 else f"{p+1}. Results and Analysis", fontsize=15)
        body = (
            f"Page {p+1}. Deep neural networks have significantly advanced visual recognition accuracy (95.4%) in recent years [1]. "
            f"Our proposed method achieves consistent improvements across 12 benchmark datasets and reduces computational cost by 18.6%. "
            f"The framework integrates an encoder and a decoder module with residual connections to preserve fine-grained features. "
            f"As shown in Table {p+1}, the performance gain holds across multiple evaluation metrics and model scales. "
            f"Finally, we discuss practical implications for real-world deployment and future research directions in academic translation."
        )
        page.insert_textbox(pymupdf.Rect(54, 95, 558, 700), body, fontsize=10.5)
    doc.set_metadata({"title": title, "author": "Research Group"})
    path = out_dir / name
    doc.save(str(path))
    doc.close()
    print(path)


build("paper_alpha.pdf", "Alpha Attention Mechanisms Study", 4)
build("paper_beta.pdf", "Beta Efficient Transformer Networks", 3)
build("paper_gamma.pdf", "Gamma Robust Visual Recognition", 3)
build("paper_foldered.pdf", "Delta Foldered Retrieval Method", 2)
