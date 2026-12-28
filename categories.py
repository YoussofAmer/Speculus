"""Sorts bills into categories.

The official Congress.gov category wins when we know it (it arrives when a bill is opened).
Otherwise the words in the title decide, helped by the committee the bill was sent to. The
committee alone decides for titles that say nothing about the subject, such as "STOP Act".

CATEGORIES maps each main category to its subcategories, and each subcategory to its
words, separated by commas. To tune the sorting, edit the words and restart the server:

- "crop" matches "crop" and "crops"; capital letters never matter
- "farm*" matches any word that starts with "farm", such as "farmer" and "farming"
- "food stamp" matches the whole phrase, and longer phrases count for more

A bill goes to the subcategory with the most points: one point per word in each entry
that matches, plus a bonus if the bill's committee handles that subject. If two tie, the one that matches earliest in the title wins.
"""
import re
from functools import lru_cache

UNSORTED = ("Uncategorized", "Not sorted yet")

CATEGORIES = {
    "Economy and work": {
        "Commerce": """
            business*, small business, small business administration, entrepreneur*, commerce, consumer,
            consumer product, retail*, patent*, trademark*, copyright*, intellectual property, antitrust,
            competition, marketplace, manufactur*, franchise*, ticket, e-commerce, supply chain, tourism,
            merger, price gouging, grocery, product safety, warranty, made in america, counterfeit*""",
        "Economics and Public Finance": """
            budget*, appropriations act, appropriation*, making appropriations, continuing resolution, debt limit, debt ceiling,
            national debt, deficit, inflation, economic growth, fiscal year, fiscal, spending, rescission*,
            balanced budget, government shutdown, shutdown""",
        "Finance and Financial Sector": """
            bank*, credit union, credit card, credit report*, loan, lend*, securities, securities exchange act,
            securities and exchange commission, asset, cdfi, investor, invest*, stock, stock exchange, financial,
            financial institution, capital market, crypto*, digital asset, stablecoin, blockchain,
            central bank digital currency, federal reserve, insurance, insurer, currency, coin, commemorative coin,
            mint coins, money laundering, venture capital, fintech, bank secrecy act""",
        "Foreign Trade and International Finance": """
            tariff*, harmonized tariff schedule, customs, trade, trade agreement, import*, export*, export control,
            duty, duties, duty-free, trade act, trade representative, de minimis, free trade, trade preference""",
        "Labor and Employment": """
            worker*, black lung, career, labor, labor standards, employ*, workforce, wage, minimum wage, overtime, pension,
            retirement plan, employee retirement income security, union, collective bargaining, workplace*, job,
            apprentice*, paid leave, sick leave, family and medical leave, occupational safety, child labor,
            unemployment, gig worker, right to work, national labor relations""",
        "Taxation": """
            tax, taxes, taxation, taxable, taxpayer, income tax, internal revenue, internal revenue code,
            internal revenue service, irs, deduction, tax credit, credit against tax, excise, gross income,
            estate tax, capital gains, health savings account, opportunity zone, tax-exempt""",
    },
    "Science, energy and infrastructure": {
        "Science, Technology, Communications": """
            technolog*, remote sensing, research act, computer, computing, pc, software, internet, online, website, broadband, spectrum, telecom*,
            wireless, 5g, 6g, artificial intelligence, ai, algorithm*, deepfake, chatbot, cyber*, data privacy,
            data broker, data center, semiconductor, chips, quantum, robot*, biotechnolog*, science, scientific,
            national science foundation, nasa, space, satellite, astronaut, social media, app, app store, tiktok,
            broadcast*, radio, television, fcc, federal communications commission, communications act, robocall*,
            telephone, nanotechnolog*, supercomput*, stem""",
        "Energy": """
            energy, home appliance, weatherization, electric utility, utility, electric, electricity, power plant, grid, nuclear energy, nuclear, oil, gas, natural gas,
            gasoline, petroleum, pipeline, coal, solar, wind energy, renewable*, hydropower, hydroelectric,
            geothermal, hydrogen, biofuel, ethanol, fuel, drilling, refinery, refineries, lng, uranium, battery,
            batteries, energy efficiency, critical mineral, strategic petroleum reserve, appliance, transformer,
            department of energy, federal energy regulatory commission""",
        "Transportation and Public Works": """
            transportation, department of transportation, highway, road, bridge, rail, railroad, railway, train,
            transit, airport, aviation, federal aviation administration, aircraft, airline, airspace, air traffic,
            pilot, flight, faa, drone, unmanned aircraft, vehicle, motor vehicle, motor carrier, truck*,
            automobile, autonomous vehicle, driver, bus, buses, port, maritime, vessel, shipping, ship,
            infrastructure, traffic, pedestrian, bicycl*, amtrak, freight, coast guard, federal building, parking""",
        "Housing and Community Development": """
            housing, home, homeowner*, homebuyer, homeless*, rent, renter, rental, tenant, landlord, mortgage,
            eviction, affordable housing, public housing, fair housing, community development, neighborhood,
            zoning, manufactured home, real estate, residential,
            department of housing and urban development""",
    },
    "Land, food and environment": {
        "Agriculture and Food": """
            agricultur*, rural, wic, nutrition assistance program, land, farm*, farm bill, crop, crop insurance, ranch*, livestock, cattle, beef, pork,
            poultry, dairy, milk, egg, meat*, grain, corn, wheat, soybean, rice, cotton, sugar, peanut, fruit,
            vegetable, specialty crop, produce, food, food safety, food security, nutrition,
            supplemental nutrition assistance, snap, school lunch, fertilizer, pesticide, seed, hemp, soil,
            department of agriculture, secretary of agriculture, usda, rural development, grower, harvest*,
            orchard, aquaculture, organic""",
        "Animals": """
            animal, animal welfare, dog, puppy, puppies, cat, pet, horse, equine, wildlife, bird, bear, wolf,
            wolves, gray wolf, endangered species, endangered species act, bee, pollinator, elephant, shark*,
            whale, veterinary, veterinarian, primate, zoo, slaughter, species, migratory bird""",
        "Environmental Protection": """
            environment*, habitat, pollut*, clean air, clean air act, clean water act, federal water pollution control act,
            emission, greenhouse, climate, climate change, carbon, epa, environmental protection agency, toxic,
            hazardous, waste, recycl*, plastic, superfund, brownfield*, pfas, perfluoroalkyl, lead pipe,
            air quality, contamina*, ozone, methane, chemical, environmental justice,
            national environmental policy act, environmental review""",
        "Public Lands and Natural Resources": """
            public land, federal land, national park, national park service, national forest, state forest, forest*, fishery, fisheries, outdoor, parcel, wilderness,
            bureau of land management, park, national monument, monument, memorial, national heritage area,
            historic site, national historic, trail, scenic river, wild and scenic, national recreation area,
            wildfire, timber, logging, mining, mine, mineral, grazing, conveyance, land exchange,
            secretary of the interior, department of the interior, bureau of ocean energy management, fish*,
            coastal, ocean*, marine, wildlife refuge, resource management plan, hunting, conservation, boundary""",
        "Water Resources Development": """
            water, water resource, water infrastructure, water supply, water project, dam, levee, flood control,
            reservoir, irrigation, drought, watershed, wetland, river basin, corps of engineers,
            army corps of engineers, bureau of reclamation, reclamation, aquifer, groundwater, harbor,
            inland waterway, waterway, dredg*, drinking water, wastewater, desalination, great lakes, canal""",
    },
    "People and society": {
        "Health": """
            health, brain injury, hiv, aids, awareness day, health care, healthcare, medic*, medicare, medicaid, hospital, physician, doctor, nurse,
            nursing, patient, drug, prescription drug, pharmac*, disease, cancer, diabetes, alzheimer*, dementia,
            vaccin*, pandemic, mental health, behavioral health, suicide, opioid, fentanyl, overdose, addiction,
            substance use, maternal, abortion*, pregnan*, reproductive, unborn, dental, telehealth, clinical, fda,
            food and drug administration, federal food drug and cosmetic act, public health, public health service act,
            health insurance, health coverage, affordable care act, insulin, therap*, treatment, organ, transplant*,
            blood, autism, tobacco, vaping, screening, surger*, surgical, caregiver, hospice, illness, syndrome,
            biomedical, national institutes of health, disorder, infant formula, title xviii of the social security act,
            title xix of the social security act""",
        "Education": """
            education*, school, student, teacher, college*, universit*, higher education, higher education act, campus*,
            student loan, pell grant, classroom, tuition, scholar*, literacy, curriculum, kindergarten,
            early childhood, head start, title ix, department of education, secretary of education,
            career and technical, charter school, academic, educator, elementary and secondary education, learning""",
        "Families": """
            family, families, child, children, childcare, child care, child welfare, foster care, foster youth,
            foster, adoption, adoptive, marriage*, parent*, kinship, domestic violence, child abuse, child support,
            youth, fatherhood, orphan*""",
        "Social Welfare": """
            social security, social security benefits, social security administration, supplemental security income,
            tanf, temporary assistance for needy families, welfare, low-income, poverty, senior, elder*,
            older americans, disability insurance, disability benefits, old-age, public assistance,
            title ii of the social security act""",
        "Civil Rights and Liberties, Minority Issues": """
            civil rights, reparation, juneteenth, civil rights act, civil liberties, discriminat*, equal rights, equality, racial, racism,
            minority, minorities, religious freedom, religious liberty, free speech, first amendment,
            voting rights act, lgbtq*, transgender, gender, sex, sexual orientation, antisemitism, black, hate,
            segregation, privacy, reparations, americans with disabilities act, disabilities, dei,
            diversity equity and inclusion, women, women's rights, islamophobia""",
        "Native Americans": """
            indian, tribal college, indian tribe, indian affairs, indian health service, tribe, tribal, native american,
            native hawaiian, alaska native, reservation, held in trust, take into trust, pueblo, navajo, cherokee,
            lumbee, indigenous, native village""",
        "Immigration": """
            immigra*, ice funding, dreamer, detention, alien, illegal alien, border, border security, border wall, border patrol,
            customs and border protection, immigration and customs enforcement, visa, asylum, refugee, citizenship,
            naturaliz*, deport*, noncitizen, migrant, sanctuary city, sanctuary cities, sanctuary jurisdiction, daca,
            h-1b, h-2a, h-2b, undocumented, birthright, immigration and nationality act, green card""",
        "Arts, Culture, Religion": """
            art, heritage month, heritage, language, artist, museum, smithsonian, music*, film, theater, humanities, library, libraries, culture,
            cultural, religio*, faith, church*, christian*, jewish, muslim, hindu, holiday, festival, diwali,
            ramadan, christmas, easter, sculpture, public broadcasting""",
        "Sports and Recreation": """
            sport*, athlet*, football, baseball, basketball, hockey, soccer, olympic*, paralympic*, ncaa,
            championship, national championship, super bowl, world cup, recreation*, stadium, golf, boxing, coach,
            world series, stanley cup, tournament, gymnast*""",
        "Social Sciences and History": """
            histor*, history month, anniversary, commemorat*, centennial, semiquincentennial, archive*,
            archaeolog*, sociolog*, genocide, statistics""",
    },
    "Security and foreign affairs": {
        "Armed Forces and National Security": """
            military, ptsd, agent orange, national cemetery, national cemeteries, cemetery, armed forces, armed services, defense, department of defense, department of war,
            secretary of defense, national defense, national security, national defense authorization act, army,
            navy, naval, air force, marine corps, space force, national guard, servicemember, service member,
            soldier, sailor, troop, veteran, veterans affairs, department of veterans affairs,
            secretary of veterans affairs, title 38, title 10, va, gi bill, weapon, missile, nuclear weapon,
            warfighter, combat, medal of honor, intelligence community, military base, reservist,
            tricare, prisoner of war""",
        "International Affairs": """
            foreign, embargo, embargoes, security assistance, defense articles, war powers resolution, hostilities, foreign assistance, foreign affairs, foreign relations, international, diploma*, embassy,
            ambassador, united nations, nato, sanctions, human rights, china, chinese, chinese communist party,
            people's republic of china, taiwan*, hong kong, russia*, ukrain*, iran*, israel*, gaza, palestin*,
            hamas, hezbollah, syria*, iraq*, afghan*, north korea, korea*, japan*, india, pakistan*, africa*,
            sudan, ethiopia*, nigeria*, europe*, venezuel*, cuba*, haiti*, mexico, latin america, caribbean,
            department of state, secretary of state, peace, treaty, foreign adversary, global, armenia*,
            azerbaijan, turkey, yemen, lebanon, saudi arabia, indo-pacific, foreign military sale, arms sale,
            proposed foreign military sale""",
        "Emergency Management": """
            emergency, emergency management, disaster, disaster relief, disaster assistance, disaster recovery,
            fema, federal emergency management agency, hurricane, tornado, earthquake, flood, flood insurance,
            first responder, firefighter, fire, stafford act, emergency response, 911, 9-1-1, storm, tsunami,
            evacuation, emergency preparedness, search and rescue""",
    },
    "Law and government": {
        "Crime and Law Enforcement": """
            crime, criminal*, prosecut*, espionage, heroin, marijuana, police*, law enforcement, law enforcement officer, prison, prisoner, inmate, jail,
            gun, firearm, ammunition, concealed carry, second amendment, assault, sexual assault, violen*, murder*,
            homicide, theft, fraud*, trafficking, human trafficking, drug trafficking, terroris*, felon*, sentenc*,
            bail, victim, offender, offense, penalties, smuggl*, cartel, gang, arson, stalking, kidnap*,
            sexual exploitation, child sexual abuse, title 18, fbi, federal bureau of investigation,
            bureau of prisons, controlled substance, controlled substances act, juvenile justice, death penalty,
            swatting, omnibus crime control and safe streets act""",
        "Law": """
            court, supreme court, district court, judge, judgeship, judicial, judiciary, litigation, lawsuit,
            civil action, jury, juries, attorney, legal, liability, tort, bankruptcy, title 28, title 11,
            injunction, injunctive relief, jurisdiction, legal services, plaintiff, arbitration, immunity""",
        "Government Operations and Politics": """
            government, secret, redistrict*, equal representation, federal government, federal agency, federal agencies, agency, agencies, federal employee,
            civil service, title 5, federal workforce, election, federal election, voter, vote, voting, ballot,
            campaign, federal election campaign act, postal, postal service, united states postal service,
            post office, facility of the united states postal service, president, presidential, executive branch,
            executive order, inspector general, inspectors general, regulatory, regulation, rulemaking,
            freedom of information, procurement, contracting, census, census bureau, district of columbia,
            council of the district of columbia, transparency, lobby*, ethics, white house,
            office of personnel management, paperwork, political, general services administration,
            office of management and budget, whistleblower, constitution of the united states""",
        "Congress": """
            congress, president pro tempore, house of representatives, speaker of the house, member of congress, members of congress,
            senate, senator, rules of the house, committee, committee on, committees,
            providing for consideration of, electing members, electing a member, capitol, congressional,
            joint session, adjourn*, sergeant at arms, library of congress, impeach*, impeaching, censur*,
            quorum, select committee, architect of the capitol""",
        "Private Legislation": """for the relief of""",
    },
}


# The latest action often names a committee, as in "Referred to the House Committee on
# Agriculture." The first match here adds COMMITTEE_POINTS to each subcategory listed, which
# settles close calls. If the title matches nothing, the first subcategory listed is used.
COMMITTEE_POINTS = 1.5
COMMITTEES = {
    "agriculture": ["Agriculture and Food"],
    "armed services": ["Armed Forces and National Security"],
    "veterans' affairs": ["Armed Forces and National Security"],
    "foreign affairs": ["International Affairs"],
    "foreign relations": ["International Affairs"],
    "intelligence": ["Armed Forces and National Security", "International Affairs"],
    "indian affairs": ["Native Americans"],
    "health education labor and pensions": ["Health", "Education", "Labor and Employment"],
    "education and workforce": ["Education", "Labor and Employment"],
    "energy and commerce": ["Health", "Energy", "Commerce", "Science, Technology, Communications",
                            "Environmental Protection"],
    "energy and natural resources": ["Public Lands and Natural Resources", "Energy"],
    "natural resources": ["Public Lands and Natural Resources", "Native Americans", "Animals"],
    "environment and public works": ["Environmental Protection", "Transportation and Public Works", "Animals"],
    "banking housing and urban affairs": ["Finance and Financial Sector", "Housing and Community Development"],
    "financial services": ["Finance and Financial Sector", "Housing and Community Development"],
    "ways and means": ["Taxation", "Social Welfare", "Foreign Trade and International Finance"],
    "committee on finance": ["Taxation", "Health", "Social Welfare", "Foreign Trade and International Finance"],
    "judiciary": ["Crime and Law Enforcement", "Immigration", "Law"],
    "commerce science and transportation": ["Transportation and Public Works", "Commerce",
                                            "Science, Technology, Communications"],
    "transportation and infrastructure": ["Transportation and Public Works", "Emergency Management",
                                          "Water Resources Development"],
    "science space and technology": ["Science, Technology, Communications", "Energy"],
    "small business": ["Commerce"],
    "budget": ["Economics and Public Finance"],
    "appropriations": ["Economics and Public Finance"],
    "oversight and government reform": ["Government Operations and Politics"],
    "homeland security and governmental affairs": ["Government Operations and Politics", "Emergency Management"],
    "homeland security": ["Emergency Management", "Immigration"],
    "house administration": ["Congress", "Government Operations and Politics"],
    "rules": ["Congress"],
}


def _compile(entry):
    stem = entry.rstrip("*")
    end = r"\w*" if entry.endswith("*") else r"s?(?!\w)"
    return stem, len(entry.split()), re.compile(rf"(?<!\w){re.escape(stem)}{end}")


def _clean(text):
    return re.sub(r"\s+", " ", text.lower().replace("’", "'").replace(",", "")).strip()


_WORDS = [((main, sub), [_compile(_clean(word)) for word in words.split(",") if word.strip()])
          for main, subs in CATEGORIES.items() for sub, words in subs.items()]


_MAIN = {sub: main for main, subs in CATEGORIES.items() for sub in subs}


def categorize(title, action="", official=None):
    """Returns (main category, subcategory) for a bill."""
    if official in _MAIN:
        return _MAIN[official], official
    action = _clean(action)
    likely, after = [], ""
    if "subcommittee on" in action:
        after = action.split("subcommittee on", 1)[1]
    elif "committee on" in action:
        # Only the first committee named: the others get smaller parts of the bill.
        first = re.split(r"\bin addition\b|\.", "committee on" + action.split("committee on", 1)[1])[0]
        likely = next((subs for name, subs in COMMITTEES.items() if name in first), [])
    found = _by_words(title, tuple(likely))
    if found == UNSORTED and likely:
        return _MAIN[likely[0]], likely[0]
    return _by_words(after) if found == UNSORTED else found


@lru_cache(maxsize=20_000)
def _by_words(title, likely=()):
    title = _clean(title)
    best, best_rank = UNSORTED, (0, 0)
    for category, words in _WORDS:
        points, first = 0, len(title)
        for stem, weight, pattern in words:
            match = stem in title and pattern.search(title)  # the plain check is much faster
            if match:
                points += weight
                first = min(first, match.start())
        if points and category[1] in likely:
            points += COMMITTEE_POINTS
        if points and (points, -first) > best_rank:
            best, best_rank = category, (points, -first)
    return best


def order():
    """Every (main category, subcategory), in the order to show them."""
    return [category for category, _ in _WORDS] + [UNSORTED]
