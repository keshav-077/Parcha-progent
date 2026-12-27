"""A small reference list of medicines common in Indian OPDs.

Used to recognise names, show the generic, fill the unit of a spoken strength and raise prompts.
It is a prompt for the doctor, not a drug database: an unknown medicine is kept exactly as heard.
"""
import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import lru_cache

# generic | classes | usual strengths in mg | adult maximum per day in mg (blank = not checked)
_GENERICS = """
Paracetamol|analgesic|125,250,500,650,1000|4000
Ibuprofen|nsaid|100,200,400,600|3200
Diclofenac|nsaid|25,50,75,100|150
Aceclofenac|nsaid|100,200|200
Naproxen|nsaid|250,500|1250
Mefenamic acid|nsaid|250,500|2000
Etoricoxib|nsaid|60,90,120|120
Nimesulide|nsaid|100|200
Ketorolac|nsaid|10|40
Piroxicam|nsaid|10,20|20
Indomethacin|nsaid|25,50,75|200
Aspirin|nsaid,antiplatelet|75,150,300,325|4000
Tramadol|opioid|50,100|400
Codeine|opioid|10,15,30|
Amoxicillin|penicillin,antibiotic|125,250,500,875|
Ampicillin|penicillin,antibiotic|250,500|
Cloxacillin|penicillin,antibiotic|250,500|
Clavulanic acid|betalactamase|125|
Piperacillin|penicillin,antibiotic||
Cefixime|cephalosporin,antibiotic|50,100,200,400|400
Cefuroxime|cephalosporin,antibiotic|125,250,500|1000
Cefpodoxime|cephalosporin,antibiotic|50,100,200|800
Cephalexin|cephalosporin,antibiotic|125,250,500|4000
Ceftriaxone|cephalosporin,antibiotic|250,500,1000,2000|4000
Cefadroxil|cephalosporin,antibiotic|250,500|2000
Azithromycin|macrolide,antibiotic|100,200,250,500|
Clarithromycin|macrolide,antibiotic|250,500|1000
Erythromycin|macrolide,antibiotic|250,500|4000
Ciprofloxacin|quinolone,antibiotic|250,500,750|1500
Levofloxacin|quinolone,antibiotic|250,500,750|750
Ofloxacin|quinolone,antibiotic|100,200,400|800
Norfloxacin|quinolone,antibiotic|400|800
Moxifloxacin|quinolone,antibiotic|400|400
Doxycycline|tetracycline,antibiotic|100|200
Metronidazole|nitroimidazole,antibiotic|200,400,500|2400
Tinidazole|nitroimidazole,antibiotic|300,500,600|2000
Ornidazole|nitroimidazole,antibiotic|500|1500
Sulfamethoxazole|sulfa,antibiotic|400,800|
Trimethoprim|antibiotic|80,160|
Nitrofurantoin|antibiotic|50,100|400
Linezolid|antibiotic|600|1200
Clindamycin|antibiotic|150,300|1800
Fluconazole|antifungal|50,100,150,200,400|
Itraconazole|antifungal|65,100,130,200|400
Terbinafine|antifungal|250|250
Clotrimazole|antifungal||
Acyclovir|antiviral|200,400,800|4000
Oseltamivir|antiviral|30,45,75|150
Albendazole|antihelminthic|400|
Ivermectin|antihelminthic|3,6,12|
Hydroxychloroquine|antimalarial|200,300,400|600
Artemether|antimalarial||
Lumefantrine|antimalarial||
Pantoprazole|ppi|20,40|80
Omeprazole|ppi|10,20,40|40
Esomeprazole|ppi|20,40|80
Rabeprazole|ppi|10,20|40
Famotidine|h2|20,40|80
Domperidone|prokinetic|10,30|30
Metoclopramide|prokinetic|10|30
Ondansetron|antiemetic|2,4,8|24
Levosulpiride|prokinetic|25,75|
Dicyclomine|antispasmodic|10,20|160
Hyoscine butylbromide|antispasmodic|10,20|100
Drotaverine|antispasmodic|40,80|240
Loperamide|antidiarrhoeal|2|16
Racecadotril|antidiarrhoeal|10,30,100|300
Sucralfate|antacid|1000|
Lactulose|laxative||
Bisacodyl|laxative|5,10|
Cetirizine|antihistamine|5,10|10
Levocetirizine|antihistamine|2.5,5|5
Fexofenadine|antihistamine|30,120,180|180
Loratadine|antihistamine|10|10
Desloratadine|antihistamine|5|5
Chlorpheniramine|antihistamine|2,4|24
Hydroxyzine|antihistamine|10,25|100
Pheniramine|antihistamine|25,50|
Montelukast|leukotriene|4,5,10|10
Salbutamol|bronchodilator|2,4|
Levosalbutamol|bronchodilator|1,2|
Formoterol|bronchodilator||
Salmeterol|bronchodilator||
Ipratropium|bronchodilator||
Budesonide|steroid||
Fluticasone|steroid||
Theophylline|bronchodilator|100,200,300,400|
Ambroxol|mucolytic|30,75|120
Bromhexine|mucolytic|4,8|
Guaifenesin|expectorant||
Dextromethorphan|cough||
Acetylcysteine|mucolytic|200,600|
Phenylephrine|decongestant|5,10|
Xylometazoline|decongestant||
Prednisolone|steroid|5,10,20,40|
Methylprednisolone|steroid|4,8,16|
Dexamethasone|steroid|0.5,4,8|
Deflazacort|steroid|6,12,24,30|
Betamethasone|steroid|0.5|
Amlodipine|ccb,antihypertensive|2.5,5,10|10
Cilnidipine|ccb,antihypertensive|5,10,20|20
Nifedipine|ccb,antihypertensive|10,20,30|
Telmisartan|arb,antihypertensive|20,40,80|80
Losartan|arb,antihypertensive|25,50,100|100
Olmesartan|arb,antihypertensive|10,20,40|40
Valsartan|arb,antihypertensive|40,80,160|320
Ramipril|acei,antihypertensive|1.25,2.5,5,10|10
Enalapril|acei,antihypertensive|2.5,5,10|40
Lisinopril|acei,antihypertensive|2.5,5,10,20|40
Metoprolol|betablocker,antihypertensive|12.5,25,50,100|400
Atenolol|betablocker,antihypertensive|25,50,100|100
Bisoprolol|betablocker,antihypertensive|1.25,2.5,5,10|20
Propranolol|betablocker_ns,antihypertensive|10,20,40,80|320
Carvedilol|betablocker_ns,antihypertensive|3.125,6.25,12.5,25|50
Hydrochlorothiazide|diuretic,antihypertensive|12.5,25|50
Chlorthalidone|diuretic,antihypertensive|6.25,12.5,25|50
Furosemide|diuretic|20,40|
Torsemide|diuretic|5,10,20,40|
Spironolactone|potassium_sparing|25,50,100|
Prazosin|antihypertensive|1,2.5,5|
Clonidine|antihypertensive|0.1|
Atorvastatin|statin|5,10,20,40,80|80
Rosuvastatin|statin|5,10,20,40|40
Simvastatin|statin|10,20,40|40
Fenofibrate|fibrate|145,160,200|
Clopidogrel|antiplatelet|75|
Warfarin|anticoagulant|1,2,3,5|
Apixaban|anticoagulant|2.5,5|20
Rivaroxaban|anticoagulant|10,15,20|
Isosorbide dinitrate|nitrate|5,10|
Isosorbide mononitrate|nitrate|10,20,30,60|
Nitroglycerin|nitrate|2.6,6.4|
Digoxin|cardiac|0.25|
Metformin|biguanide,antidiabetic|250,500,850,1000|2550
Glimepiride|sulfonylurea,antidiabetic|0.5,1,2,3,4|8
Gliclazide|sulfonylurea,antidiabetic|30,40,60,80|320
Sitagliptin|gliptin,antidiabetic|25,50,100|100
Vildagliptin|gliptin,antidiabetic|50,100|100
Teneligliptin|gliptin,antidiabetic|20|40
Linagliptin|gliptin,antidiabetic|5|5
Dapagliflozin|sglt2,antidiabetic|5,10|10
Empagliflozin|sglt2,antidiabetic|10,25|25
Pioglitazone|antidiabetic|7.5,15,30|45
Voglibose|antidiabetic|0.2,0.3|0.9
Insulin|insulin,antidiabetic||
Levothyroxine|thyroid|0.0125,0.025,0.05,0.075,0.088,0.1,0.112,0.125,0.15|
Carbimazole|antithyroid|5,10,20|
Alprazolam|benzodiazepine|0.25,0.5,1|4
Clonazepam|benzodiazepine|0.25,0.5,1,2|
Lorazepam|benzodiazepine|1,2|
Zolpidem|hypnotic|5,10|10
Escitalopram|ssri|5,10,20|20
Sertraline|ssri|25,50,100|200
Fluoxetine|ssri|10,20,40|80
Amitriptyline|tca|10,25,50,75|150
Nortriptyline|tca|10,25|
Gabapentin|neuropathic|100,300,400|3600
Pregabalin|neuropathic|50,75,150|600
Methylcobalamin|vitamin|0.5,1.5|
Phenytoin|antiepileptic|100,300|
Levetiracetam|antiepileptic|250,500,750,1000|3000
Sodium valproate|antiepileptic|200,300,500|
Carbamazepine|antiepileptic|100,200,400|1600
Cinnarizine|antivertigo|25,75|
Betahistine|antivertigo|8,16,24|48
Prochlorperazine|antiemetic|5|
Sumatriptan|triptan|25,50,100|200
Flunarizine|migraine|5,10|10
Thiocolchicoside|muscle_relaxant|4,8|16
Chlorzoxazone|muscle_relaxant|250,500|
Tizanidine|muscle_relaxant|2,4|36
Baclofen|muscle_relaxant|10,25|
Allopurinol|gout|100,300|800
Febuxostat|gout|40,80|80
Colchicine|gout|0.5|
Methotrexate|dmard|2.5,5,7.5,10,15|
Tamsulosin|urology|0.4|0.8
Sildenafil|pde5|25,50,100|100
Tadalafil|pde5|2.5,5,10,20|20
Tranexamic acid|haemostatic|250,500|4000
Norethisterone|hormone|5|
Medroxyprogesterone|hormone|2.5,5,10|
Progesterone|hormone|100,200,300,400|
Ferrous ascorbate|iron|100|
Folic acid|vitamin|0.4,1,5|
Calcium carbonate|calcium|250,500,1250|
Cholecalciferol|vitamin||
Ascorbic acid|vitamin|100,500|
Zinc|vitamin|10,20,50|
Oral rehydration salts|ors||
Serratiopeptidase|enzyme|5,10,15|
Trypsin chymotrypsin|enzyme||
Mupirocin|topical_antibiotic||
Fusidic acid|topical_antibiotic||
Framycetin|topical_antibiotic||
Permethrin|topical||
Silver sulfadiazine|sulfa,topical||
Sulfasalazine|sulfa|500,1000|
"""

# brand = generic + generic  (only the ingredients; a strength is never taken from here)
_BRANDS = """
Dolo,Crocin,Calpol,Pacimol,Fepanil,Metacin,Tylenol=Paracetamol
Brufen=Ibuprofen
Combiflam,Flexon,Ibugesic Plus=Ibuprofen+Paracetamol
Voveran,Voltaren,Dynapar,Reactin,Volini=Diclofenac
Zerodol,Hifenac,Aceclo=Aceclofenac
Zerodol-P,Hifenac-P,Aceclo Plus=Aceclofenac+Paracetamol
Zerodol-SP,Hifenac-D,Aceclo-SP=Aceclofenac+Paracetamol+Serratiopeptidase
Naprosyn=Naproxen
Meftal,Ponstan=Mefenamic acid
Meftal-Spas=Mefenamic acid+Dicyclomine
Meftal-P=Mefenamic acid
Nucoxia,Etoshine,Etozox=Etoricoxib
Nise,Nimulid=Nimesulide
Ketorol=Ketorolac
Ecosprin,Disprin,Loprin=Aspirin
Ecosprin-AV=Aspirin+Atorvastatin
Ultracet=Tramadol+Paracetamol
Mox,Novamox,Amoxil=Amoxicillin
Augmentin,Clavam,Moxikind-CV,Moxclav,Advent=Amoxicillin+Clavulanic acid
Taxim-O,Zifi,Mahacef,Cefix=Cefixime
Ceftum,Zocef=Cefuroxime
Monocef-O,Cepodem,Gudcef=Cefpodoxime
Monocef,Ceftrax=Ceftriaxone
Sporidex,Phexin=Cephalexin
Azithral,Azee,Zithrox,Azax=Azithromycin
Claribid=Clarithromycin
Ciplox,Cifran=Ciprofloxacin
Levoflox,Levomac,Loxof=Levofloxacin
Oflox,Zanocin,Zenflox=Ofloxacin
Norflox=Norfloxacin
Norflox-TZ=Norfloxacin+Tinidazole
Zenflox-OZ,O2,Oflox-OZ=Ofloxacin+Ornidazole
Doxt,Doxy=Doxycycline
Flagyl,Metrogyl=Metronidazole
Bactrim,Septran=Sulfamethoxazole+Trimethoprim
Niftran,Martifur=Nitrofurantoin
Zocon,Forcan=Fluconazole
Candiforce,Canditral=Itraconazole
Candid=Clotrimazole
Acivir,Zovirax=Acyclovir
Zentel,Bandy,Noworm=Albendazole
Ivermectol=Ivermectin
HCQS=Hydroxychloroquine
Pan,Pantocid,Pantop=Pantoprazole
Pan-D,Pantocid-D,Pantop-D=Pantoprazole+Domperidone
Omez=Omeprazole
Omez-D=Omeprazole+Domperidone
Nexpro=Esomeprazole
Razo,Rablet,Veloz=Rabeprazole
Razo-D,Rablet-D,Veloz-D=Rabeprazole+Domperidone
Domstal=Domperidone
Perinorm,Reglan=Metoclopramide
Emeset,Ondem,Vomikind,Zofer=Ondansetron
Cyclopam=Dicyclomine+Paracetamol
Buscopan=Hyoscine butylbromide
Drotin=Drotaverine
Imodium,Eldoper=Loperamide
Redotil=Racecadotril
Duphalac=Lactulose
Dulcolax=Bisacodyl
Cetzine,Okacet,Alerid,Cetcip=Cetirizine
Levocet,Xyzal,Teczine=Levocetirizine
Allegra=Fexofenadine
Atarax=Hydroxyzine
Avil=Pheniramine
Montair,Montek=Montelukast
Montair-LC,Montek-LC,Levocet-M=Montelukast+Levocetirizine
Sinarest,Cheston Cold,Wikoryl=Paracetamol+Chlorpheniramine+Phenylephrine
Asthalin=Salbutamol
Levolin=Levosalbutamol
Foracort,Budamate=Budesonide+Formoterol
Seroflo=Salmeterol+Fluticasone
Budecort=Budesonide
Duolin=Levosalbutamol+Ipratropium
Ascoril-LS=Ambroxol+Levosalbutamol+Guaifenesin
Mucolite=Ambroxol
Otrivin=Xylometazoline
Wysolone,Omnacortil=Prednisolone
Medrol=Methylprednisolone
Dexona=Dexamethasone
Defcort=Deflazacort
Betnovate=Betamethasone
Amlong,Amlokind,Stamlo,Norvasc,Amlopres=Amlodipine
Cilacar=Cilnidipine
Telma,Telmikind,Telvas,Telsartan=Telmisartan
Telma-H=Telmisartan+Hydrochlorothiazide
Telma-AM,Telmikind-AM=Telmisartan+Amlodipine
Losar,Repace,Losacar=Losartan
Olmezest,Olmat=Olmesartan
Cardace=Ramipril
Envas=Enalapril
Listril=Lisinopril
Met XL,Metolar,Betaloc,Seloken=Metoprolol
Aten,Tenormin=Atenolol
Concor=Bisoprolol
Inderal,Ciplar=Propranolol
Lasix=Furosemide
Dytor=Torsemide
Aldactone=Spironolactone
Atorva,Lipitor,Storvas,Aztor=Atorvastatin
Rosuvas,Crestor,Rozavel=Rosuvastatin
Clopilet,Deplatt,Plavix=Clopidogrel
Clopitab-A,Deplatt-A=Clopidogrel+Aspirin
Eliquis=Apixaban
Xarelto=Rivaroxaban
Sorbitrate=Isosorbide dinitrate
Monotrate=Isosorbide mononitrate
Nitrocontin=Nitroglycerin
Lanoxin=Digoxin
Glycomet,Glucophage,Gluformin,Okamet=Metformin
Glycomet-GP,Gluconorm-G,Glimestar-M=Glimepiride+Metformin
Amaryl,Glimisave=Glimepiride
Diamicron=Gliclazide
Januvia,Istavel=Sitagliptin
Janumet,Istamet=Sitagliptin+Metformin
Galvus,Jalra=Vildagliptin
Galvus Met,Jalra-M=Vildagliptin+Metformin
Trajenta=Linagliptin
Forxiga,Oxra=Dapagliflozin
Jardiance=Empagliflozin
Mixtard,Human Mixtard,Huminsulin,Lantus,Basalog,Novorapid,Humalog,Actrapid,Tresiba,Insulatard=Insulin
Thyronorm,Eltroxin,Thyrox=Levothyroxine
Neomercazole=Carbimazole
Alprax,Restyl,Trika=Alprazolam
Rivotril,Clonotril,Lonazep=Clonazepam
Ativan=Lorazepam
Nexito,Cipralex=Escitalopram
Tryptomer=Amitriptyline
Gabapin,Neurontin=Gabapentin
Lyrica,Pregalin=Pregabalin
Eptoin,Dilantin=Phenytoin
Levipil,Keppra=Levetiracetam
Tegretol=Carbamazepine
Stugeron=Cinnarizine
Vertin=Betahistine
Stemetil=Prochlorperazine
Sibelium=Flunarizine
Myoril=Thiocolchicoside
Sirdalud=Tizanidine
Zyloric=Allopurinol
Febutaz,Feburic,Zurig=Febuxostat
Folitrax=Methotrexate
Urimax,Veltam=Tamsulosin
Viagra,Manforce,Penegra=Sildenafil
Tadacip,Cialis=Tadalafil
Pause,Trapic,Tranostat=Tranexamic acid
Primolut-N,Regestrone=Norethisterone
Deviry,Meprate=Medroxyprogesterone
Susten=Progesterone
Orofer-XT=Ferrous ascorbate+Folic acid
Folvite=Folic acid
Shelcal=Calcium carbonate+Cholecalciferol
Calcirol,Uprise-D3,D-Rise=Cholecalciferol
Limcee,Celin=Ascorbic acid
Nurokind,Methycobal=Methylcobalamin
Electral,ORS,Walyte=Oral rehydration salts
Chymoral Forte=Trypsin chymotrypsin
T-Bact=Mupirocin
Fucidin=Fusidic acid
Soframycin=Framycetin
Silverex=Silver sulfadiazine
"""

_ALIASES = {
    "acetaminophen": "Paracetamol", "pcm": "Paracetamol", "glyceryl trinitrate": "Nitroglycerin",
    "thyroxine": "Levothyroxine", "vitamin d3": "Cholecalciferol", "vitamin d": "Cholecalciferol",
    "vitamin c": "Ascorbic acid", "vitamin b12": "Methylcobalamin", "mecobalamin": "Methylcobalamin",
    "frusemide": "Furosemide", "cotrimoxazole": "Sulfamethoxazole", "co-trimoxazole": "Sulfamethoxazole",
    "aciclovir": "Acyclovir", "cefalexin": "Cephalexin", "valproate": "Sodium valproate",
    "hyoscine": "Hyoscine butylbromide", "calcium": "Calcium carbonate", "isabgol": "", "ors": "Oral rehydration salts",
}


@dataclass(frozen=True)
class Generic:
    name: str
    classes: frozenset[str]
    strengths: tuple[float, ...]
    max_mg: float | None


@dataclass(frozen=True)
class Match:
    label: str  # the listed spelling of what was said (brand or generic)
    generics: tuple[Generic, ...]
    is_brand: bool
    score: float

    @property
    def generic_name(self) -> str:
        return " + ".join(g.name for g in self.generics)

    @property
    def classes(self) -> set[str]:
        return set().union(*(g.classes for g in self.generics))


def key(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()


@lru_cache
def tables() -> tuple[dict[str, Generic], dict[str, tuple[str, tuple[Generic, ...], bool]]]:
    generics: dict[str, Generic] = {}
    for line in _GENERICS.strip().splitlines():
        name, classes, strengths, top = line.split("|")
        generics[name] = Generic(
            name, frozenset(classes.split(",")), tuple(float(x) for x in strengths.split(",") if x),
            float(top) if top else None,
        )
    index = {key(n): (n, (g,), False) for n, g in generics.items()}
    for line in _BRANDS.strip().splitlines():
        brands, parts = line.split("=")
        contents = tuple(generics[p] for p in parts.split("+"))
        for brand in brands.split(","):
            index[key(brand)] = (brand, contents, True)
    for alias, target in _ALIASES.items():
        if target:
            index.setdefault(alias, (target, (generics[target],), False))
    return generics, index


def suggestions() -> list[dict]:
    """Every known name with its generic, for the medicine box on the prescription."""
    _, index = tables()
    seen = {}
    for label, contents, brand in index.values():
        seen[label] = {"name": label, "generic": " + ".join(g.name for g in contents) if brand else "",
                       "strengths": [f"{s:g} mg" for s in contents[0].strengths] if len(contents) == 1 else []}
    return sorted(seen.values(), key=lambda x: x["name"].lower())


def vocabulary() -> list[str]:
    """Hints for the speech model: brands and generics often said in an OPD."""
    generics, index = tables()
    brands = [label for label, _, brand in index.values() if brand]
    return list(dict.fromkeys(brands + list(generics)))[:400]


_FORMS = re.compile(
    r"\b(tab|tabs|tablet|tablets|cap|caps|capsule|capsules|syp|syrup|inj|injection|drops?|cream|ointment|gel|"
    r"inhaler|sachet|spray|insulin|forte|mg|mcg|ml|gm?|\d+(\.\d+)?)\b", re.IGNORECASE)


def lookup(name: str) -> Match | None:
    """Exact first, then a close spelling. Returns None rather than guess."""
    _, index = tables()
    cleaned = key(_FORMS.sub(" ", name))
    for candidate in (key(name), cleaned):
        if candidate in index:
            label, contents, brand = index[candidate]
            return Match(label, contents, brand, 1.0)
    if not cleaned:
        return None
    if "+" in name or " and " in name.lower():
        parts = [lookup(p) for p in re.split(r"\+|\band\b", name, flags=re.IGNORECASE)]
        if len(parts) > 1 and all(parts):
            contents = tuple(dict.fromkeys(g for p in parts for g in p.generics))
            return Match(name.strip(), contents, False, min(p.score for p in parts))
    best, second = (0.0, ""), 0.0
    for candidate in index:
        if abs(len(candidate) - len(cleaned)) > 3:
            continue
        score = SequenceMatcher(None, cleaned, candidate).ratio()
        if score > best[0]:
            best, second = (score, candidate), best[0]
        elif score > second:
            second = score
    if len(cleaned) >= 5 and best[0] >= 0.86 and best[0] - second >= 0.04:
        label, contents, brand = index[best[1]]
        return Match(label, contents, brand, best[0])
    return None
