# Tree metrics

How the trees were checked against photos (2027-01): each leafy kind is drawn alone against
the sky in `lab.html` (the game's own tree-models.js and trees.js, six trees a kind) and
scored on the same measures as photos of single trees.

Measures, each the median of the six trees, a pass when inside the photos' range (min..max):

- porosity: sky inside the crown's outline
- solidity: the outline's area over its convex hull's
- rough: the outline's length over the hull's
- lumcv: light and shade in the crown (standard deviation of luminance over its mean)
  (these four over the crown's top, down 0.45 of its width, the crown scaled to 240 px wide)
- depth: the crown's height over the tree's; wh: the crown's width over the tree's height
  (shape-ranges.json: read by eye from the whole-tree photos)

Photos: `sources.json` (Wikimedia Commons titles, licences, thumbnails), the crown's box in
each (`boxes.json`, fractions of the picture), their scores `photo-metrics.json`.

    export TREE_WORK=/some/scratch
    python fetch.py                     # the photos (slowly)
    python photos.py                    # score them: photo-metrics.json, masks.jpg
    EXTRA='&self=1' python shoot.py $TREE_WORK/now broadleaf oak pine eucalypt conifer
    python score.py now broadleaf oak pine eucalypt conifer
    python shape.py now broadleaf oak pine eucalypt conifer

(`&self=1`: crowns receive shadows, as the near ones do in the game.)
Needs numpy, scipy and Pillow, and Chrome (scripts/smoke_browser.py finds it).
