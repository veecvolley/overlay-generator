import re, unicodedata, requests
from bs4 import BeautifulSoup

def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"\s+", " ", s).strip().upper()

def find_ffvb_id_by_name(club_name: str, comit_codes=("077",), ligue_codes=()):
    target = norm(club_name)
    urls = []
    # Adressier par COMITE
    for c in comit_codes:
        urls.append(f"https://www.ffvbbeach.org/ffvbapp/adressier/rech_aff.php?id_club=&ws_list_dep=&ws_new_comit={c}&ws_new_ligue=0")
    # Adressier par LIGUE
    for l in ligue_codes:
        urls.append(f"https://www.ffvbbeach.org/ffvbapp/adressier/rech_aff.php?id_club=&ws_list_dep=&ws_new_comit=0&ws_new_ligue={l}")

    for url in urls:
        html = requests.get(url, timeout=20).text
        soup = BeautifulSoup(html, "html.parser")
        # chaque ligne de tableau contient: [N° FFVB] [Label] [Nom du Club] [...]
        for tr in soup.select("table tr"):
            tds = [td.get_text(strip=True) for td in tr.find_all("td")]
            if len(tds) >= 3:
                club_id, _, name = tds[0], tds[1], tds[2]
                if norm(name) == target:
                    return club_id
    return None

# Exemple:
print(find_ffvb_id_by_name("FS VAL D'EUROPE ESBLY COUPVRAY VB", comit_codes=("077",)))
