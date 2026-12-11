"""Writes catalog.json: the websites the app can browse, with their sections (popular, latest…) and genres.

Every address uses {page} for the page number and {q} for a search. Run tools/check_catalog.py afterwards: it opens
each one in the real browser and reports the ones that no longer work (sites change).
"""
import json
from pathlib import Path


def genres(pattern, items):
    return [{"label": label, "url": pattern.format(slug=slug, page="{page}")} for slug, label in items]


TNL = "https://tunovelaligera.com"
tnl_genres = [
    ("accion", "Acción"), ("artes-marciales", "Artes marciales"), ("aventura", "Aventura"), ("ciencia-ficcion", "Ciencia ficción"),
    ("comedia", "Comedia"), ("drama", "Drama"), ("fantasia", "Fantasía"), ("harem", "Harem"), ("historico", "Histórico"),
    ("horror", "Horror"), ("josei", "Josei"), ("maduro", "Maduro"), ("misterio", "Misterio"), ("novela-china", "Novela china"),
    ("novela-japonesa", "Novela japonesa"), ("novela-koreana", "Novela coreana"), ("novela-original", "Novela original"),
    ("web-novel", "Novela web"), ("psicologico", "Psicológico"), ("romance", "Romance"), ("seinen", "Seinen"),
    ("shounen", "Shounen"), ("sobrenatural", "Sobrenatural"), ("tragedia", "Tragedia"), ("vida-escolar", "Vida escolar"),
    ("wuxia", "Wuxia"), ("xianxia", "Xianxia"), ("xuanhuan", "Xuanhuan"), ("recuento-de-vida", "Recuento de vida"),
    ("ecchi", "Ecchi"), ("mecha", "Mecha"), ("adulto", "Adulto"),
]
rr_tags = [
    ("action", "Action"), ("adventure", "Adventure"), ("comedy", "Comedy"), ("drama", "Drama"), ("fantasy", "Fantasy"),
    ("horror", "Horror"), ("mystery", "Mystery"), ("romance", "Romance"), ("sci_fi", "Sci-fi"), ("tragedy", "Tragedy"),
    ("litrpg", "LitRPG"), ("progression", "Progression"), ("reincarnation", "Reincarnation"), ("magic", "Magic"),
    ("harem", "Harem"), ("gamelit", "GameLit"),
]
nf_genres = [
    "Action", "Adventure", "Comedy", "Drama", "Fantasy", "Harem", "Historical", "Horror", "Josei", "Martial Arts", "Mature",
    "Mecha", "Mystery", "Psychological", "Romance", "School Life", "Sci-fi", "Seinen", "Shoujo", "Shounen", "Slice of Life",
    "Supernatural", "Tragedy", "Wuxia", "Xianxia", "Xuanhuan", "Yaoi", "Adult", "Ecchi", "Gender Bender",
]
fwn_genres = [
    "Action", "Adventure", "Comedy", "Drama", "Eastern", "Ecchi", "Fantasy", "Game", "Harem", "Historical", "Horror", "Josei",
    "Martial Arts", "Mature", "Mecha", "Mystery", "Psychological", "Reincarnation", "Romance", "School Life", "Sci-fi", "Seinen",
    "Shoujo", "Shounen", "Slice of Life", "Supernatural", "System", "Tragedy", "Wuxia", "Xianxia", "Xuanhuan", "Yaoi",
]
sh_genres = [
    ("9", "Action"), ("8", "Adventure"), ("7", "Comedy"), ("903", "Drama"), ("19", "Fantasy"), ("1015", "Harem"),
    ("21", "Historical"), ("37", "Isekai"), ("1180", "LitRPG"), ("907", "Martial Arts"), ("20", "Mature"), ("909", "Mystery"),
    ("910", "Psychological"), ("6", "Romance"), ("912", "Sci-fi"), ("914", "Slice of Life"), ("5", "Supernatural"), ("38", "Fanfiction"),
]
SH = "https://www.scribblehub.com/series-finder/?sf=1"
CHECK = "Puede abrir una ventana un momento para pasar una verificación."

catalog = [
    {
        "id": "tunovelaligera", "name": "TuNovelaLigera", "lang": "es", "url": TNL,
        "search": TNL + "/?s={q}&post_type=wp-manga",
        "sections": [
            {"label": "Populares", "url": TNL + "/novelas/page/{page}/?m_orderby=views"},
            {"label": "Tendencia", "url": TNL + "/novelas/page/{page}/?m_orderby=trending"},
            {"label": "Mejor valoradas", "url": TNL + "/novelas/page/{page}/?m_orderby=rating"},
            {"label": "Nuevas", "url": TNL + "/novelas/page/{page}/?m_orderby=new-manga"},
        ],
        "genres": genres(TNL + "/genero/{slug}/page/{page}/", tnl_genres),
    },
    {
        "id": "royalroad", "name": "Royal Road", "lang": "en", "url": "https://www.royalroad.com",
        "search": "https://www.royalroad.com/fictions/search?title={q}",
        "sections": [
            {"label": "Popular this week", "url": "https://www.royalroad.com/fictions/weekly-popular?page={page}"},
            {"label": "Best rated", "url": "https://www.royalroad.com/fictions/best-rated?page={page}"},
            {"label": "Trending", "url": "https://www.royalroad.com/fictions/active-popular?page={page}"},
            {"label": "Latest updates", "url": "https://www.royalroad.com/fictions/latest-updates?page={page}"},
            {"label": "Rising stars", "url": "https://www.royalroad.com/fictions/rising-stars?page={page}"},
            {"label": "Completed", "url": "https://www.royalroad.com/fictions/complete?page={page}"},
        ],
        "genres": genres("https://www.royalroad.com/fictions/search?tagsAdd={slug}&orderBy=popularity&page={page}", rr_tags),
        "note": CHECK,
    },
    {
        "id": "novelfull", "name": "NovelFull", "lang": "en", "url": "https://novelfull.com",
        "search": "https://novelfull.com/search?keyword={q}",
        "sections": [
            {"label": "Most popular", "url": "https://novelfull.com/most-popular?page={page}"},
            {"label": "Latest releases", "url": "https://novelfull.com/latest-release-novel?page={page}"},
            {"label": "Completed", "url": "https://novelfull.com/completed-novel?page={page}"},
            {"label": "Hot", "url": "https://novelfull.com/hot-novel?page={page}"},
        ],
        "genres": [{"label": g, "url": "https://novelfull.com/genre/" + g.replace(" ", "+") + "?page={page}"} for g in nf_genres],
        "note": CHECK,
    },
    {
        "id": "freewebnovel", "name": "FreeWebNovel", "lang": "en", "url": "https://freewebnovel.com",
        "sections": [
            {"label": "Most popular", "url": "https://freewebnovel.com/sort/most-popular/{page}"},
            {"label": "Latest novels", "url": "https://freewebnovel.com/sort/latest-novel/{page}"},
            {"label": "Latest releases", "url": "https://freewebnovel.com/sort/latest-release/{page}"},
            {"label": "Completed", "url": "https://freewebnovel.com/sort/completed-novel/{page}"},
        ],
        "genres": [{"label": g, "url": "https://freewebnovel.com/genre/" + g.replace(" ", "+") + "/{page}"} for g in fwn_genres],
        "note": "En esta web no hay buscador: se explora por secciones y géneros. " + CHECK,
    },
    {
        "id": "scribblehub", "name": "Scribble Hub", "lang": "en", "url": "https://www.scribblehub.com",
        "search": SH + "&sh={q}&sort=ratings&order=desc",
        "sections": [
            {"label": "Top rated", "url": SH + "&sort=ratings&order=desc&pg={page}"},
            {"label": "Most favorited", "url": SH + "&sort=favorites&order=desc&pg={page}"},
            {"label": "Most read", "url": SH + "&sort=pageviews&order=desc&pg={page}"},
            {"label": "Newest", "url": SH + "&sort=dateadded&order=desc&pg={page}"},
            {"label": "Recently updated", "url": SH + "&sort=lastchdate&order=desc&pg={page}"},
        ],
        "genres": [{"label": label, "url": SH + f"&gi={gid}&sort=ratings&order=desc&pg=" + "{page}"} for gid, label in sh_genres],
        "note": CHECK,
    },
]
Path(__file__).parent.parent.joinpath("catalog.json").write_text(json.dumps(catalog, ensure_ascii=False, indent=1), encoding="utf-8")
print("sites:", len(catalog), "| entries:", sum(len(s.get("sections", [])) + len(s.get("genres", [])) for s in catalog))
