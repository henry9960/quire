"""What a book is about, in a short set of themes, instead of the subject labels library catalogues give it.

A theme is found by its own words: in the title, the labels and the description, and by how often they come up in the text."""
import re
from collections.abc import Iterable

# name: (words that settle it in a title, label or category, words that only point to it, and count when the text is full of them)
_FACTS = {
    "AI": (r"\bA\.?I\.?\b|(?i:artificial intelligence|machine learning|neural net|chatgpt|co-intelligence)", r"\bAIs?\b|(?i:\bLLMs?\b|chatgpt|gpt-4|machine learning|artificial intelligence)"),
    "Technology": (r"(?i)\btechnolog|\bcomputers?\b|\binternet\b|software|programming", r"(?i)\b(software|internet|computers?|algorithms?|silicon valley)\b"),
    "Product management": (r"(?i)product manage|\bPM interview|lean product|new products|product develop", r"(?i)\b(product managers?|product management|product-market fit|mvp|user stories|roadmap)\b"),
    "Design": (r"(?i)\bdesign(ers?|ing)?\b(?! your life)|typograph|user experience|\bUX\b", r"(?i)\b(designers?|design thinking|prototyp\w+|usability|wireframes?)\b"),
    "Startups": (r"(?i)start-?ups?\b|entrepreneur|lean manufactur", r"(?i)\b(start-?ups?|founders?|venture capital|entrepreneurs?)\b"),
    "Leadership": (r"(?i)leadership|\bmanagers?\b(?! interview| job)|\bmanaging\b|personnel manage|supervis", r"(?i)\b(great managers?|employees?|leadership|direct reports?|your team)\b"),
    "Business": (r"(?i)\bbusiness|\bcompan(y|ies)\b|corporat|industrial manage", r"(?i)\b(revenue|competitors?|shareholders?|profits?|business model)\b"),
    "Marketing": (r"(?i)marketing|advertis|\bbrand|consumers?\b", r"(?i)\b(marketers?|marketing|advertis\w+|brands?|consumers?)\b"),
    "Communication": (r"(?i)communicat|rhetoric|public speaking|conversation|negotiat", r"(?i)\b(communicat\w+|listeners?|misunderst\w+|body language)\b"),
    "Careers": (r"(?i)career|job (hunt|search|interview)|\binterview\b|vocational|designing your life", r"(?i)\b(interviewers?|resumes?|cover letters?|job search|careers?|recruiters?)\b"),
    "Psychology": (r"(?i)psycholog|personalit|human behaviou?r|surrounded by|cognitive|\bmind\b", r"(?i)\b(psycholog\w+|personalit\w+|behaviou?rs?|cognitive|subconscious)\b"),
    "Self-improvement": (r"(?i)self-(help|improve|actual)|personal (growth|develop)|\bhabits?\b|designing your life|success", r"(?i)\b(habits?|life design|your purpose|mindset|procrastinat\w+|meditation)\b"),
    "Sociology": (r"(?i)sociolog|social (science|class|change)|\bsociety\b", r"(?i)\b(sociolog\w+|social norms?|inequality|social class)\b"),
    "Science": (r"(?i)(?<!social )(?<!political )(?<!computer )\bsciences?\b(?! fiction)|physics|biolog|chemistry|astronom|evolution", r"(?i)\b(scientists?|physicists?|molecules?|quantum|genes?|galax\w+)\b"),
    "Nature": (r"(?i)\bnature\b|environment|climate|ecolog|animals", r"(?i)\b(climate change|ecosystems?|species|wildlife|forests?)\b"),
    "Health": (r"(?i)\bhealth|medicin|nutrition|fitness|\bsleep\b", r"(?i)\b(patients?|diet|disease|exercise|vitamins?)\b"),
    "Money": (r"(?i)financ|invest(ing|ment|or)|\bmoney\b|\bwealth", r"(?i)\b(investors?|investing|stocks?|portfolios?|interest rates?)\b"),
    "Economics": (r"(?i)\beconomics?\b(?! */)(?<!& economics)", r"(?i)\b(economists?|inflation|gdp|monetary)\b"),
    "Politics": (r"(?i)politic|government|democracy", r"(?i)\b(politicians?|elections?|democra\w+|parliament|senators?)\b"),
    "Philosophy": (r"(?i)philosoph|\bethics\b|stoic", r"(?i)\b(philosophers?|philosophy|stoics?|aristotle|nietzsche|kant)\b"),
    "Religion": (r"(?i)religio|spiritual|christian|islam|buddhis", r"(?i)\b(scripture|jesus|buddha|prophets?|prayers?)\b"),
    "History": (r"(?i)\bhistor(y|ical)\b(?! fiction)|world war|ancient", r"(?i)\b(centur(y|ies)|empires?|emperors?|treaty|medieval)\b"),
    "True crime": (r"(?i)true crime|murderers", None),
    "Biography": (r"(?i)biograph|memoir", None),
    "Travel": (r"(?i)\btravel|voyages", None),
    "Food": (r"(?i)cook(ing|ery|book)|\bfood\b|recipes", r"(?i)\b(tablespoons?|teaspoons?|recipes?|preheat)\b"),
    "Art": (r"(?i)\barts?\b(?! of)|painting|photograph|architecture", None),
    "Music": (r"(?i)\bmusic", None),
}
_STORIES = {
    "Fiction": (r"(?i)(?<!non)(?<!non-)\bfiction\b|\bnovels?\b|short stories", None),
    "Sci-fi": (r"(?i)science fiction|sci-?fi|dystopia|space opera|time travel", r"(?i)\b(spaceships?|starships?|androids?|hyperspace|galactic|aliens?)\b"),
    "Fantasy": (r"(?i)fantasy|magic|\bcastle in\b|dragons?|wizards?|fairy tale", r"(?i)\b(castles?|magic(al)?|wizards?|dragons?|witch(es)?|spells?|wolf)\b"),
    "Mystery": (r"(?i)myster(y|ies)|detective|crime fiction|whodunit", r"(?i)\b(detectives?|inspector|alibi|murdered|suspects?)\b"),
    "Thriller": (r"(?i)thriller|suspense|\bspy\b|espionage", None),
    "Horror": (r"(?i)horror|ghost stories|vampires?", None),
    "Romance": (r"(?i)romance|love stories", None),
    "Historical fiction": (r"(?i)historical fiction", None),
    "Classics": (r"(?i)\bclassics?\b", None),
    "Young adult": (r"(?i)young adult|juvenile fiction|teenage|bildungsroman", r"(?i)\b(classmates?|homeroom|middle school|high school)\b"),
    "Japanese": (r"(?i)\bjapan", None),
    "Comics": (r"(?i)comics?\b|manga|graphic novel", None),
    "Poetry": (r"(?i)poetry|\bpoems?\b", None),
    "Plays": (r"(?i)\bdrama\b|\bplays\b", None),
}
_RULES = {name: tuple(re.compile(r) if r else None for r in rules) for name, rules in (_FACTS | _STORIES).items()}
NAMES, STORIES = tuple(_RULES), frozenset(_STORIES)
_OFTEN, _MOST = 8, 3  # this many times in every 10,000 words says as much as a word in the title; the most themes one book gets


def themes(title: str, labels: Iterable[str] = (), description: str = "", text: str = "") -> list[str]:
    """The themes of a book, the clearest first. Labels are its tags and the categories it is in."""
    labels, words = list(labels), max(5000, text.count(" ") + 1)
    about, scores = re.sub(r"<[^>]+>", " ", description), {}
    for name, (settles, points) in _RULES.items():
        score = 3 * bool(settles.search(title)) + 2 * min(2, sum(bool(settles.search(x)) for x in labels))
        score += min(1.5, .75 * len(settles.findall(about)))
        if points and text:
            score += min(4, 3 * len(points.findall(text)) * 10_000 / words / _OFTEN)
        if score >= 1.5:
            scores[name] = score
    # A story that is full of forests isn't about nature, and a book about work isn't a mystery.
    is_story = max((scores.get(n, 0) for n in _STORIES), default=0) if any(_RULES["Fiction"][0].search(x) for x in (title, about, *labels)) else 0
    scores = {n: s for n, s in scores.items() if (n in _STORIES) == bool(is_story)}
    return sorted(scores, key=lambda n: (-scores[n], NAMES.index(n)))[:_MOST]
