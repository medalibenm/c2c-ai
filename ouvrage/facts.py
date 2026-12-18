"""Propose the dossier facts (01_context_schema.yaml) from the CDC. The user confirms them."""
import logging
import re

from . import llm
from .textutil import parse_number, strip_accents

log = logging.getLogger("ouvrage.facts")


def facts_schema(rp):
    props = {}
    for k, spec in rp.schema["facts"].items():
        t = spec.get("type")
        if t == "enum":
            props[k] = llm.nullable(llm.enum(spec["values"]))
        elif t == "number":
            props[k] = llm.nullable(llm.NUM)
        elif t == "bool":
            props[k] = llm.nullable(llm.BOOL)
        elif t == "list":
            item = llm.enum(spec["values"]) if spec.get("values") else llm.STR
            props[k] = llm.nullable(llm.arr(item))
        else:
            props[k] = llm.nullable(llm.STR)
    return llm.obj({"facts": llm.obj(props), "evidence": llm.arr(llm.obj({"fact": llm.STR, "quote": llm.STR}))})


def propose_facts(doc, rp):
    text = doc.text
    try:
        if llm.is_offline():
            raise llm.LLMError("offline")
        spec = "\n".join(f"- {k} ({v.get('type')}{': ' + ', '.join(map(str, v['values'])) if v.get('values') else ''}) – {(v.get('note') or '').strip()[:160]}"
                         for k, v in rp.schema["facts"].items())
        system = ("Tu lis un cahier des charges (marché public, Algérie) et proposes le profil du dossier. "
                  "Ne devine pas : laisse null ce que le document ne permet pas de déduire. Montants en DA TTC. "
                  "Pour chaque fait renseigné, donne une courte citation exacte du document dans evidence.")
        user = f"Faits à remplir :\n{spec}\n\nDocument :\n{text[:120000]}"
        out = llm.json_call(system, user, facts_schema(rp), tier="extract", max_tokens=4000)
        return {"facts": out["facts"], "evidence": out.get("evidence", []), "method": "llm"}
    except llm.LLMError as e:
        if str(e) != "offline":
            log.warning("facts LLM failed: %s – heuristics", e)
        return {"facts": heuristic_facts(text), "evidence": [], "method": "heuristic"}


def heuristic_facts(text):
    t = strip_accents(text)
    f = {}
    for pat, val in [(r"universit|ecole nationale|ecole superieure|centre de recherche|cerist", "epst_universite"),
                     (r"ministere", "administration_centrale"), (r"direction de wilaya|direction de la .* de la wilaya", "services_deconcentres"),
                     (r"\bapc\b|commune de|\bapw\b", "collectivite_locale"), (r"banque d'algerie", "banque_algerie"),
                     (r"\bepic\b", "epic_fonds_publics"), (r"\bspa\b|entreprise publique economique|\bepe\b", "entreprise_publique_economique")]:
        if re.search(pat, t):
            f["buyer_type"] = val
            break
    f["funding"] = "bailleur_international" if re.search(r"erasmus|banque mondiale|union europeenne|bailleur|\bpnud\b|\bbad\b", t) else "budget_national"
    sup = bool(re.search(r"fourniture|acquisition|equipement", t))
    srv = bool(re.search(r"prestation|service|saas|maintenance|developpement|formation", t))
    f["nature"] = "mixte" if sup and srv else "fournitures" if sup else "services" if srv else None
    cats = []
    for pat, c in [(r"serveur|ordinateur|micro-ordinateur|imprimante|portable|onduleur|nas\b", "hardware"), (r"reseau|cablage|switch|wifi|fibre", "network"),
                   (r"licence", "software_licence"), (r"saas|en ligne|abonnement|plateforme", "saas"), (r"developpement|sur mesure|application", "custom_dev"),
                   (r"integration|interfacage|interconnexion", "integration"), (r"hebergement|heberge", "hosting"), (r"maintenance|sav\b|service apres", "maintenance"),
                   (r"formation", "training"), (r"videosurveillance|camera|controle d'acces", "cctv_security")]:
        if re.search(pat, t):
            cats.append(c)
    f["it_categories"] = cats
    m = re.search(r"montant[^.\n]{0,80}?(\d[\d \u202f.]{4,})\s*(?:da|dinars)", t)
    f["amount_ttc_dzd"] = parse_number(m.group(1)) if m else None
    if re.search(r"capacites minimales", t):
        f["procedure"] = "ao_ouvert_capacites_minimales"
    elif re.search(r"appel d'offres? (national |international )?(ouvert|restreint)", t):
        f["procedure"] = "ao_restreint" if "restreint" in t[:3000] else "ao_ouvert"
    elif re.search(r"gre a gre", t):
        f["procedure"] = "gre_a_gre_apres_consultation"
    elif re.search(r"consultation", t):
        f["procedure"] = "consultation"
    else:
        f["procedure"] = None
    f["price_type"] = ("revisable" if re.search(r"prix[^.\n]{0,40}\brevisables?\b", t) and not re.search(r"non revisables?", t)
                       else "ferme" if re.search(r"prix[^.\n]{0,40}fermes", t) else None)
    personal = bool(re.search(r"donnees personnelles|donnees a caractere personnel|etudiant|patient|citoyen|scolarite|dossier medical|salarie|employe", t))
    f["personal_data"] = "ordinary" if personal else "none"
    f["provider_processes_data"] = bool(set(cats) & {"saas", "hosting", "maintenance", "custom_dev"}) or None
    if re.search(r"heberge[^.\n]{0,120}(europe|etranger|france|hors d'algerie|usa|cloud public)", t):
        f["hosting"] = "provider_abroad"
    elif re.search(r"heberge[^.\n]{0,120}(en algerie|territoire national)", t):
        f["hosting"] = "provider_in_algeria"
    elif "saas" in cats or "hosting" in cats:
        f["hosting"] = None
    else:
        f["hosting"] = "on_premise_buyer" if cats else None
    f["connected_to_network"] = True if set(cats) & {"saas", "network", "custom_dev", "software_licence", "hosting", "cctv_security", "hardware"} else None
    f["training_needed"] = True if "formation" in t else None
    f["public_facing"] = True if re.search(r"citoyen|usagers|etudiants|grand public", t) else None
    f["foreign_bidders_allowed"] = True if re.search(r"international|etrangers?", t) and "appel d'offres international" in t else (False if re.search(r"national", t) else None)
    m = re.search(r"(\d+)\s*lots?\b", t)
    f["lots_count"] = int(m.group(1)) if m else None
    return f
