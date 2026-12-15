# Reusing `extraction_core` in Another Project

`extraction_core/` has zero knowledge of any specific business. To reuse it in another project:

1. Copy `extraction_core/` into your project.
2. Create `profiles/<your_business>.yaml` defining `fields`, `merge_key`, `unit_aliases`, and `number_words`.
3. Call `run_extraction()`:

```python
from pathlib import Path
from extraction_core import ExtractionOptions, load_profile, run_extraction

profile = load_profile("profiles/hardware.yaml")
images = [Path("slip_page1.jpg").read_bytes(), Path("slip_page2.jpg").read_bytes()]
result = run_extraction(images=images, profile=profile, options=ExtractionOptions(output_language="en"))

for line in result.lines:
    print(line.line_no, line.product_name, line.quantity, line.unit, line.unit_price)
```

## Scaling Beyond 50,000 Catalogue Aliases

Currently `extraction_core/embeddings.py` loads all float32 vectors from MySQL `catalogue_embeddings` into an L2-normalised NumPy matrix for exact cosine similarity. For catalogues exceeding ~50,000 aliases, replace `EmbeddingIndex.from_db()` / `EmbeddingIndex.search()` with a dedicated vector database such as **Qdrant** or **PostgreSQL + pgvector** while keeping the `CatalogueRetriever` interface unchanged.
