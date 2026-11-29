"""避難所が足りない町：国土地理院「指定緊急避難場所・指定避難所データ」（市町村が登録した最新の指定状況）と
住民基本台帳の人口から、市区町村ごとに「避難所1か所あたりの住民数」と、災害の種類ごとの避難場所の数を比べる。

収容人数はこのデータに含まれないため、「入りきれない人数」は計算しない（施設の数で比べる）。
利用上の注意（国土地理院）：本データは市町村が登録したもので、最新でない・未掲載の場合がある。最新は各市町村に確認。
「指定緊急避難場所」（災害から命を守るために逃げる場所。災害の種類ごとに指定）と
「指定避難所」（家に戻れない人がしばらく過ごす場所）は別のもの。"""
import csv
import io
import re
from collections import defaultdict

from lib import oc

GSI = "https://hinanmap.gsi.go.jp/hinanjocp/"
PAGE = GSI + "hinanbasho/koukaidate.html"
SHELTER = GSI + "defaultFtpData/csv/mergeFromCity_1.csv"   # 指定避難所
PLACE = GSI + "defaultFtpData/csv/mergeFromCity_2.csv"     # 指定緊急避難場所
POP_PAGE = "https://www.soumu.go.jp/main_sosiki/jichi_gyousei/daityo/jinkou_jinkoudoutai-setaisuu.html"
HAZ = ["洪水", "崖崩れ、土石流及び地滑り", "高潮", "地震", "津波", "大規模な火事", "内水氾濫", "火山現象"]
HAZ_SHORT = {"崖崩れ、土石流及び地滑り": "土砂災害", "大規模な火事": "大火事"}


def norm(name):
    """名前の書き方の違いをそろえる（空白、郡名の有無、ヶ/ケ）。"""
    n = re.sub(r"[\s\u3000]", "", name or "")
    n = re.sub(r"^(北海道|東京都|京都府|大阪府|.{2,3}県)(.+?郡)(.+[町村])$", r"\1\3", n)
    return n.replace("ヶ", "ケ").replace("ヵ", "カ")


def rows(url, name):
    b = oc.get(url, timeout=300, cache=name, headers={"Referer": PAGE})
    t = b.decode("utf-8-sig", errors="replace")
    r = list(csv.DictReader(io.StringIO(t)))
    oc.check(len(r) > 10000, "%s の件数が少なすぎます(%d)" % (name, len(r)))
    return r


def population():
    """住基「市区町村別 年齢階級別人口（総計）」の 計 の行から、都道府県名＋市区町村名 → 人口。政令市は市全体の行も使う。"""
    import openpyxl
    c = [a for a in oc.anchors(POP_PAGE, r"\.xlsx?$") if "総計" in a[1] and "年齢" in a[1] and "市区町村" in a[1]]
    oc.check(c, "住民基本台帳の市区町村別人口の表が見つかりません")
    u, text = c[0][0], c[0][1]
    wb = openpyxl.load_workbook(io.BytesIO(oc.get(u, timeout=300, cache="pop_" + u.rsplit("/", 1)[-1])), read_only=True, data_only=True)
    pop = {}
    for r in wb.worksheets[0].iter_rows(values_only=True):
        if not r or len(r) < 5 or not re.fullmatch(r"\d{6}", str(r[0] or "").strip()):
            continue
        if str(r[3] or "").strip() != "計" or str(r[2] or "").strip() in ("", "-") or str(r[2]).strip().endswith("郡"):
            continue
        p = oc.num(r[4])
        if p:
            pop[norm(str(r[1]).strip() + str(r[2]).strip())] = (str(r[0])[:5], p)
    oc.check(len(pop) > 1700, "人口表の市区町村が少なすぎます(%d)" % len(pop))
    m = re.search(r"令和(\d+)年?住民基本台帳", text)
    return u, pop, ("%d年1月1日" % (2018 + int(m.group(1)))) if m else ""


KSJ = "https://nlftp.mlit.go.jp/ksj/gml/"
P20_PAGE = KSJ + "datalist/KsjTmplt-P20.html"


def ksj_counts():
    """国土数値情報「避難施設」（2012年度）の市区町村ごとの施設数。最新データの登録漏れを見分ける目安に使う。"""
    try:
        import shapefile
    except ImportError:
        oc.log("pyshp がないため登録漏れの確認を省略"); return {}
    html = oc.decode(oc.get(P20_PAGE))
    urls = sorted(set(u if u.startswith("http") else "https://nlftp.mlit.go.jp" + (u if u.startswith("/") else "/ksj/gml/" + u.lstrip("./"))
                      for u in re.findall(r"""['"]([^'"]*P20-12_\d\d_GML\.zip)['"]""", html)))
    urls = [u for u in urls if "/data/" in u]
    cnt = defaultdict(int)
    for u in urls:
        files = oc.unzip(oc.get(u, cache="p20_" + u.rsplit("/", 1)[-1]))
        shp = [k for k in files if k.lower().endswith(".shp")][0][:-4]
        f = lambda e: io.BytesIO(next(v for k, v in files.items() if k.lower() == (shp + e).lower()))
        for rec in shapefile.Reader(shp=f(".shp"), dbf=f(".dbf"), shx=f(".shx"), encoding="cp932").iterRecords():
            cnt[re.sub(r"\D", "", str(rec[0]))[:5]] += 1
    return cnt


def run():
    sh = rows(SHELTER, "gsi_shelter.csv")
    pl = rows(PLACE, "gsi_place.csv")
    key = "都道府県名及び市町村名"
    oc.check(key in sh[0] and key in pl[0] and all(h in pl[0] for h in HAZ), "データの項目名が想定と違います: %s" % list(pl[0])[:12])
    ns = defaultdict(int)
    for r in sh:
        ns[norm(r[key])] += 1
    nh = defaultdict(lambda: defaultdict(int)); npl = defaultdict(int)
    for r in pl:
        m = norm(r[key]); npl[m] += 1
        for h in HAZ:
            if str(r.get(h, "")).strip() == "1":
                nh[m][h] += 1
    pop_url, pop, when = population()
    out, miss = [], []
    for m in set(ns) | set(npl):
        if m not in pop:
            miss.append(m); continue
        code, p = pop[m]
        if p < 1000:
            continue
        x = {"city": m, "pref": oc.pref_name(code), "pop": p, "n": ns.get(m, 0), "np": npl.get(m, 0),
             "per": round(p / ns[m]) if ns.get(m) else None}
        for h in HAZ:
            x["h_" + str(HAZ.index(h))] = nh[m][h]
        out.append(x)
    oc.log("突き合わせ", len(out), "名前が合わない", len(miss), miss[:10])
    old = ksj_counts()
    for x in out:
        code = pop[x["city"]][0]
        # 政令市は区ごとの施設数を足す
        o = old.get(code) or sum(v for k, v in old.items() if k[:4] == code[:4] and k != code and code.endswith("00"))
        x["incomplete"] = bool(o and (x["n"] + x["np"]) < 0.3 * o)
    bad = [x["city"] for x in out if x["incomplete"]]
    oc.log("登録が少ない可能性", len(bad), bad[:10])
    oc.check(len(out) > 1500, "人口と突き合わせられた市区町村が少なすぎます(%d)" % len(out))
    note = ("国土地理院「指定緊急避難場所・指定避難所データ」は市町村が登録したもので、最新でない場合や未掲載の場合があります。"
            "最新の指定状況は必ず各市町村に確認してください。"
            "「指定避難所」は家に戻れない人がしばらく過ごす場所、「指定緊急避難場所」は災害から命を守るために逃げる場所で、災害の種類ごとに指定されます。"
            "このデータには収容人数が含まれないため、施設の数で比べています。施設の広さ・収容人数は施設ごとに大きく違います。"
            "登録が極端に少ない市区町村（2012年度の国土数値情報の施設数の3割未満）は、登録漏れの可能性があるためランキングから除いています。"
            "人口は住民基本台帳（%s）。" % when)
    cols = [{"key": "city", "label": "市区町村"}, {"key": "per", "label": "避難所1か所あたりの住民", "type": "num", "unit": "人", "bar": True},
            {"key": "n", "label": "指定避難所", "type": "num"}, {"key": "np", "label": "指定緊急避難場所", "type": "num"},
            {"key": "pop", "label": "人口", "type": "num"}]
    per = sorted([x for x in out if x["per"] and not x["incomplete"]], key=lambda x: -x["per"])
    R = [{"id": "per", "tab": "避難所1か所あたり", "title": "避難所1か所あたりの住民が多い市区町村",
          "desc": "人口÷登録されている指定避難所の数。多いほど、1か所に多くの人が集まる計算。避難所の指定のしかた（大きな施設を少数か、小さな施設を多数か）は市区町村ごとに違います。", "rows": per, "columns": cols,
          "method": note, "trend": oc.trend(per, "pref", 50, "市区町村", "市区町村"), "share_label": "city", "share_value": "per"}]
    for h in ("洪水", "地震"):
        k = "h_" + str(HAZ.index(h)); s = HAZ_SHORT.get(h, h)
        for x in out:
            x["per_" + k] = round(x["pop"] / x[k]) if x[k] else None
        rr = sorted([x for x in out if x["per_" + k] and x[k] >= 3 and not x["incomplete"]], key=lambda x: -x["per_" + k])
        if not rr:
            continue
        R.append({"id": k, "tab": s, "title": "%sのときの避難場所1か所あたりの住民が多い市区町村" % s,
                  "desc": "人口÷%sに対応した指定緊急避難場所の数（3か所以上ある市区町村）。" % s,
                  "rows": rr, "method": note, "share_label": "city", "share_value": "per_" + k,
                  "columns": [{"key": "city", "label": "市区町村"}, {"key": "per_" + k, "label": "%s対応の避難場所1か所あたりの住民" % s, "type": "num", "unit": "人", "bar": True},
                              {"key": k, "label": "%s対応の避難場所" % s, "type": "num"}, {"key": "pop", "label": "人口", "type": "num"}]})
    tp = sum(x["pop"] for x in out); tn = sum(x["n"] for x in out)
    meta = {"data_period": "避難所：国土地理院（%s取得） / 人口：住民基本台帳（%s）" % (oc.today(), when),
            "stats": [{"label": "登録されている指定避難所", "value": len(sh), "unit": "か所"},
                      {"label": "全国の避難所1か所あたりの住民", "value": round(tp / tn), "unit": "人"},
                      {"label": "1か所あたり3,000人を超える市区町村", "value": sum(1 for x in per if x["per"] > 3000), "unit": "市区町村"},
                      {"label": "登録漏れの可能性があり除いた市区町村", "value": len(bad), "unit": "市区町村"}],
            "sources": [{"name": "指定緊急避難場所・指定避難所データ", "org": "国土地理院", "url": "https://www.gsi.go.jp/bousaichiri/hinanbasho.html",
                         "license": "国土地理院コンテンツ利用規約。市町村が登録したデータのため最新でない・未掲載の場合があり、最新は各市町村に確認してください。",
                         "retrieved": oc.today()},
                        {"name": "住民基本台帳に基づく人口", "org": "総務省", "url": pop_url, "license": "公共データ利用規約"}]}
    oc.write(meta, R, search=[{"n": x["city"], "s": x["pref"], "k": [["指定避難所", "%d か所" % x["n"]], ["1か所あたり", "%s 人" % ("{:,}".format(x["per"]) if x["per"] else "—")],
                                                                    ["指定緊急避難場所", "%d か所" % x["np"]]]} for x in out])


if __name__ == "__main__":
    oc.main(run)
