# service/converter.py
import csv
import tempfile
from pathlib import Path
from typing import Dict, Any, List
import unicodedata
import re
from collections import defaultdict


def clean_text(value: str) -> str:
    """magyar komment: extra idézőjelek, whitespace takarítás, idézők teljes kigyomlálása."""
    if value is None:
        return ""

    txt = str(value)

    # minden idézőjel kuka
    txt = txt.replace('"', "")

    # eleje-vége space le
    txt = txt.strip()

    # több space → egy space
    txt = re.sub(r"\s+", " ", txt)

    return txt

HEADER_ALIASES = {
    "sku": "sku",
    "cikkszam": "sku",
    "azonosito": "sku",

    "nev": "name",
    "name": "name",
    "termek_nev": "name",
    "termeknev": "name",
    "megnevezes": "name",

    "netto_ar": "net_price",
    "netto_ar_": "net_price",
    "netto_ar_ft": "net_price",
    "netto": "net_price",
    "ar_netto": "net_price",
    "beszerzesi_ar": "net_price",
    "net_price": "net_price",

    "gross_price": "gross_price",
    "gross_price_": "gross_price",
    "gross_pric": "gross_price",
    "gross": "gross_price",
    "brutto_ar": "gross_price",
    "brutto_ar_": "gross_price",
    "brutto": "gross_price",
    "bruttoar": "gross_price",
    "ar_brutto": "gross_price",

    "keszlet": "stock",
    "stock": "stock",
    "raktarkeszlet": "stock",
    "elerheto_darab": "stock",
    "darab": "stock",           
    "mennyiseg": "stock",       
    "qty": "stock",             
    "quantity": "stock",        
    "db": "stock",              
}



def normalize_header_name(raw: str) -> str:
    """magyar komment: ékezetek leszedése, kisbetű, space → _"""
    if raw is None:
        return ""
    # ékezetek leszedése
    nfkd = unicodedata.normalize("NFKD", str(raw))
    ascii_only = "".join(c for c in nfkd if not unicodedata.combining(c))
    # kisbetű, szóköz/pont/stb → _
    lowered = ascii_only.strip().lower()
    slug = re.sub(r"[^a-z0-9]+", "_", lowered)
    slug = re.sub(r"_+", "_", slug).strip("_")
    return slug


def parse_number(value: str) -> float:
    """magyar komment: '1 260', '1.260,50', '1260 Ft' → float"""
    if value is None:
        return 0.0
    txt = str(value).strip()
    if not txt:
        return 0.0

    txt = txt.lower().replace("db", "")
    txt = re.sub(r"[^\d,.,-]", "", txt)

    separators = [m.start() for m in re.finditer(r"[.,]", txt)]

    def drop_all_seps(s: str) -> str:
        return s.replace(".", "").replace(",", "")

    if not separators:
        pass  # sima szám
    elif len(separators) == 1:
        sep_idx = separators[0]
        fractional = txt[sep_idx + 1:]
        if 1 <= len(fractional) <= 2:
            txt = txt.replace(",", ".")
        else:
            txt = drop_all_seps(txt)
    else:
        last_sep = separators[-1]
        fractional = txt[last_sep + 1:]
        base = txt[:last_sep]
        has_inner_sep = any(p < last_sep for p in separators[:-1])

        if 1 <= len(fractional) <= 2 and not (len(fractional) == 1 and has_inner_sep):
            # utolsó szeparátor legyen a tizedes, a többi ezerelés -> töröljük
            base_clean = drop_all_seps(base)
            decimal_part = fractional
            txt = f"{base_clean}.{decimal_part}"
        else:
            # túl sok pont/vessző: mindet töröljük (pl. 1.2.0 -> 120)
            txt = drop_all_seps(txt)

    try:
        return float(txt)
    except ValueError:
        return 0.0


def is_effectively_empty(row: List[str]) -> bool:
    """
    Sor akkor üres, ha minden cella whitespace vagy csak triviális írásjelek (pl. vessző/pont/idézőjel).
    Ez kiszűri a "majdnem üres" sorokat is.
    """
    for cell in row:
        if cell is None:
            continue
        raw = str(cell).strip()
        if not raw:
            continue
        cleaned = clean_text(raw)
        # ha marad betű/szám karakter, akkor nem üres
        signal = re.sub(r'[\s"\'.,;:_\-]', "", cleaned)
        if signal:
            return False
    return True


def convert(file_storage, form_data) -> Dict[str, Any]:
    """
    - beolvassa a feltöltött CSV-t
    - header-eket normalizálja
    - üres sorok kidobása
    - plan alapján opcionálisan:
        * nettó → bruttó ár számítás
        * duplikált SKU-k kezelése (készlet aggregálás)
        * készlet / szám mezők normalizálása
    - visszaad metaadatokat + kiír egy temp CSV fájlt letöltéshez
    """

    if not file_storage.filename:
        raise ValueError("Nincs fájlnév a feltöltött CSV-hez.")

    original_name = file_storage.filename

    # ===== CSV beolvasás =====
    file_storage.stream.seek(0)
    raw = file_storage.read()

    # egyszerű dekódolás – most feltételezzük, hogy normális UTF-8
    text_data = raw.decode("utf-8-sig", errors="replace")
    lines = text_data.splitlines()

    if not lines:
        raise ValueError("Üres CSV fájl.")

    # dialect becslés (elválasztó: , vagy ;)
    sniffer = csv.Sniffer()
    try:
        dialect = sniffer.sniff(lines[0])
    except csv.Error:
        dialect = csv.excel
        dialect.delimiter = ";"

    reader = csv.reader(lines, dialect)
    rows = list(reader)

    if not rows:
        raise ValueError("Nem sikerült sorokat kiolvasni a CSV-ből.")

    raw_header = rows[0]
    data_rows = rows[1:]

    # ===== PLAN / PLATFORM =====
    plan = form_data.get("plan") or "basic"
    shop_type = form_data.get("platform") or "none"

    # plan alap logika
    # alap csomag: fejlec/oszlop javitas + netto->brutto konverzio
    opt_clean_headers = True
    opt_net_to_gross = True
    opt_normalize_stock = False
    opt_dedupe_sku = False

    if plan == "standard":
        # standard csomag: alap + keszlet normalizalas es duplikalt SKU kezeles
        opt_normalize_stock = True
        opt_dedupe_sku = True
    elif plan != "basic":
        # fallback - kezeljuk basic-kent
        plan = "basic"

    # csak azért, hogy a template-ben legyen egy "options" lista
    options: List[str] = []
    if opt_clean_headers:
        options.append("clean_headers")
    if opt_net_to_gross:
        options.append("net_to_gross")
    if opt_normalize_stock:
        options.append("normalize_stock")
    if opt_dedupe_sku:
        options.append("dedupe_sku")

    messages: List[str] = []

    # ===== HEADER NORMALIZÁLÁS =====
    normalized_header: List[str] = []
    for col in raw_header:
        norm = normalize_header_name(col)
        canonical = HEADER_ALIASES.get(norm, norm)  # ha nem ismert, marad az alap
        normalized_header.append(canonical)

    if opt_clean_headers:
        header = normalized_header
    else:
        # ha nincs clean_headers opció, marad az eredeti
        header = raw_header

    # indexek kanonikus nevek alapján (akkor is kell, ha eredeti header-t írunk ki)
    index_by_name: Dict[str, int] = {}
    for idx, col in enumerate(normalized_header):
        if col and col not in index_by_name:
            index_by_name[col] = idx

    # ===== "Tisztítás": üres sorok kiszűrése =====
    cleaned_rows: List[List[str]] = []
    for r in data_rows:
        if is_effectively_empty(r):
            continue
        cleaned_rows.append(list(r))  # másolat

    messages.append(f"Eredeti sorok (header nélkül): {len(data_rows)}")
    messages.append(f"Tisztítás után sorok: {len(cleaned_rows)}")

    # ===== Szöveges mezők tisztítása (SKU + name) =====
    sku_idx = index_by_name.get("sku")
    name_idx = index_by_name.get("name")

    for row in cleaned_rows:
        if sku_idx is not None and sku_idx < len(row):
            row[sku_idx] = clean_text(row[sku_idx])
        if name_idx is not None and name_idx < len(row):
            row[name_idx] = clean_text(row[name_idx])

# ===== Nettó → Bruttó (27% ÁFA) =====
    if opt_net_to_gross:
        net_idx = index_by_name.get("net_price")
        
        if net_idx is None:
            messages.append(
                f"FIGYELEM: Nettó ár oszlop nem található! "
                f"Elérhető oszlopok: {', '.join(index_by_name.keys())}"
            )
        else:
            # ha még nincs gross_price oszlop, hozzáadjuk a végére
            if "gross_price" not in index_by_name:
                index_by_name["gross_price"] = len(header)
                if opt_clean_headers:
                    header.append("gross_price")
                else:
                    header.append("Bruttó ár")
                for row in cleaned_rows:
                    row.append("")

            gross_idx = index_by_name["gross_price"]

            # Bruttó ár számítása MINDEN sorra
            calculated_count = 0
            for row in cleaned_rows:
                if net_idx >= len(row):
                    continue
                    
                net_raw = row[net_idx]
                if not net_raw or not str(net_raw).strip():
                    continue
                    
                net_val = parse_number(net_raw)
                if net_val == 0:
                    continue
                    
                gross_val = round(net_val * 1.27)
                
                # Gross oszlop bővítése ha kell
                while gross_idx >= len(row):
                    row.append("")
                
                # Bruttó ár beírása (felülírja a régit ha volt)
                row[gross_idx] = str(int(gross_val))
                calculated_count += 1

            messages.append(f"Nettó → bruttó számítás elvégezve (27% ÁFA) - {calculated_count} sor.")

    # ===== Készlet normalizálása (egész szám) =====
    if opt_normalize_stock and "stock" in index_by_name:
        stock_idx = index_by_name["stock"]

        for row in cleaned_rows:
            if stock_idx >= len(row):
                continue
            stock_raw = row[stock_idx]
            stock_val = int(round(parse_number(stock_raw)))
            row[stock_idx] = str(stock_val)

        messages.append("Készlet mező normalizálva (egész szám).")

    # ===== Pontos duplikált sorok FELMÉRÉSE (nem törlés) =====
    exact_dupe_count = 0
    seen_rows = set()

    for row in cleaned_rows:
        key = tuple(row)
        if key in seen_rows:
            exact_dupe_count += 1
        else:
            seen_rows.add(key)

    if exact_dupe_count > 0:
        messages.append(
            f"Pontos duplikált sorokat találtam: {exact_dupe_count} db "
            f"(SKU szinten aggregálva lesznek, ha a csomagod támogatja)."
        )
    else:
        messages.append("Pontos duplikált sorokat nem találtam.")

    # ===== Duplikált SKU-k kezelése (mennyiség összege + konfliktusok) =====
    if opt_dedupe_sku and "sku" in index_by_name:
        stock_idx = index_by_name.get("stock")
        sku_idx = index_by_name["sku"]

        if stock_idx is None:
            messages.append(
                "Duplikált SKU-k potenciálisan összegezhetők lennének, de nincs mennyiség/készlet mező, "
                "ezért a sorokat változatlanul hagytam (biztonsági mód)."
            )
        else:
            grouped: Dict[str, List[List[str]]] = defaultdict(list)

            for row in cleaned_rows:
                if sku_idx >= len(row):
                    grouped[f"__NO_SKU__{id(row)}"].append(row)
                    continue

                sku_val = (row[sku_idx] or "").strip()
                if not sku_val:
                    grouped[f"__EMPTY_SKU__{id(row)}"].append(row)
                    continue

                grouped[sku_val].append(row)

            aggregated_rows: List[List[str]] = []
            affected_sku_count = 0
            merged_row_extra_count = 0
            conflict_rows: List[List[str]] = []

            net_idx = index_by_name.get("net_price")
            gross_idx = index_by_name.get("gross_price")

            for sku, rows_for_sku in grouped.items():
                # technikai/no-sku csoportok: nem piszkáljuk
                if sku.startswith("__NO_SKU__") or sku.startswith("__EMPTY_SKU__"):
                    aggregated_rows.extend(rows_for_sku)
                    continue

                if len(rows_for_sku) == 1:
                    aggregated_rows.append(rows_for_sku[0])
                    continue

                # több sor ugyanazzal a SKU-val → bontás kompatibilis és konfliktusos sorokra
                base = list(rows_for_sku[0])
                compatible_rows = [base]
                local_conflicts: List[List[str]] = []

                for r in rows_for_sku[1:]:
                    is_compatible = True

                    if name_idx is not None and name_idx < len(base) and name_idx < len(r):
                        if clean_text(base[name_idx]) != clean_text(r[name_idx]):
                            is_compatible = False

                    if net_idx is not None and net_idx < len(base) and net_idx < len(r):
                        if parse_number(base[net_idx]) != parse_number(r[net_idx]):
                            is_compatible = False

                    if gross_idx is not None and gross_idx < len(base) and gross_idx < len(r):
                        if parse_number(base[gross_idx]) != parse_number(r[gross_idx]):
                            is_compatible = False

                    if is_compatible:
                        compatible_rows.append(r)
                    else:
                        local_conflicts.append(r)

                # ha csak 1 kompatibilis sor van, akkor nincs mit összegezni
                if len(compatible_rows) == 1:
                    aggregated_rows.append(base)
                    conflict_rows.extend(local_conflicts)
                    continue

                # itt már van mit összegezni
                affected_sku_count += 1
                merged_row_extra_count += len(compatible_rows) - 1

                total_stock = 0
                for r in compatible_rows:
                    if stock_idx < len(r):
                        total_stock += int(round(parse_number(r[stock_idx])))

                if stock_idx >= len(base):
                    base.extend([""] * (stock_idx - len(base) + 1))

                base[stock_idx] = str(total_stock)
                aggregated_rows.append(base)

                # konfliktusos sorokat külön sorokként megtartjuk
                conflict_rows.extend(local_conflicts)

            # végső lista: 1 sor / kompatibilis SKU + minden konfliktus külön
            cleaned_rows = aggregated_rows + conflict_rows

            if affected_sku_count > 0:
                messages.append(
                    f"Duplikált SKU-k mennyisége összegezve {affected_sku_count} cikknél, "
                    f"összesen {merged_row_extra_count} extra sorból."
                )
            else:
                messages.append("SKU szinten nem találtam összevonható duplikátumot.")

            if conflict_rows:
                messages.append(
                    f"{len(conflict_rows)} sor ugyanazzal a SKU-val, de eltérő név/ár miatt nem lett összevonva "
                    f"(kézi ellenőrzés javasolt)."
                )

    # ===== Tisztított CSV kiírása temp fájlba =====
    tmp_dir = Path(tempfile.gettempdir())
    cleaned_name = f"cleaned_{original_name}"
    output_path = tmp_dir / cleaned_name

    # magyar komment:
    # CP1250: Excel-barát kimenet (ékezetek szépen jelennek meg)
    with output_path.open("w", newline="", encoding="cp1250", errors="replace") as f:
        writer = csv.writer(f, delimiter=dialect.delimiter)
        writer.writerow(header)
        writer.writerows(cleaned_rows)

    # ===== Visszatérési struktúra =====
    return {
        "file_name": original_name,
        "rows": rows,                    # nyers sorok (header + data)
        "cleaned_rows": cleaned_rows,    # tisztított data sorok
        "header": header,
        "options": options,
        "plan": plan,
        "shop_type": shop_type,
        "messages": messages,
        "output_path": str(output_path),  # letöltéshez kell
        "output_name": cleaned_name,
    }