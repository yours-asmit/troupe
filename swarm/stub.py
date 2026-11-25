"""Demo mode. Templated text with no model behind it, so the whole app can be
tried for free. The app labels everything it produces as demo text."""
import re

PRESETS = {
    "travel": dict(
        match=r"travel|trip|city break|backpack|holiday",
        niche="Slow travel on a small budget", name="Odo",
        hint="Dry, observational. Notices the small odd detail. Short sentences.",
        audience="People with ten days off and a modest budget",
        tagline="Small trips, closely observed.",
        voice=["Short declarative sentences. Often three in a row.",
               "Finds the one odd detail and builds the post on it.",
               "Never uses the words 'hidden gem', 'paradise' or 'bucket list'."],
        sample="The best seat on most trains is the one facing backwards. You see what you missed.",
        pillars=["Train days", "One-bag packing", "Eating cheaply", "Getting lost well", "Off-season towns"],
        facts=["Regional trains stop in the places express trains only photograph.",
               "One bag means no queue, no carousel and no excuses.",
               "The lunch menu is the dinner menu at half the price.",
               "A wrong turn costs twenty minutes and usually pays them back.",
               "In November the town belongs to the people who live there."],
        off=["visa advice", "border politics"],
        look="Flat gouache travel posters, two or three colours, long shadows",
        hooks=["Start here with {t}.", "{T}: most advice has it backwards.", "Five quiet minutes on {t}.",
               "The cheap version of {t}.", "Before packing: {t}.", "Nobody asks about {t}. Odd."],
        bodies=["Pick one street. Walk it twice. The second time is the trip.",
                "Guidebooks count sights. Count benches instead. A town with good benches wants you to stay.",
                "Set a timer. Sit down. Write what you hear, then what you smell. That is the souvenir.",
                "Spend on the bed, save on the view. Windows are free once you are outside.",
                "Socks, charger, pen, paper map. The pen matters more than you think.",
                "Look at what locals carry. If nobody has a tote bag, the market is closed."],
        closers=["Save it for the next long weekend.", "What small thing did you notice last?",
                 "Send it to the friend who overpacks.", "More of this tomorrow. Smaller, probably."]),
    "relationship": dict(
        match=r"relationship|dating|couple|marriage|communicat",
        niche="Everyday relationship communication", name="Tully",
        hint="Warm and direct. Asks one good question. Gives exact words to say.",
        audience="Couples who keep having the same small argument",
        tagline="Better words for ordinary arguments.",
        voice=["Speaks to 'you two', warmly and without jargon.",
               "Always offers one exact sentence to try, in quotation marks.",
               "Ends on a question rather than a verdict."],
        sample="Try swapping 'you never listen' for 'can I have five minutes of just you?'",
        pillars=["Small repairs", "Asking clearly", "Shared chores", "Time together", "Saying no kindly"],
        facts=["A repair works best while it is still small enough to laugh about.",
               "Hints feel polite to send and confusing to receive.",
               "The chore is rarely the point; being noticed is.",
               "Fifteen planned minutes beat a whole distracted evening.",
               "A kind no today saves you both a resentful yes."],
        off=["naming who is at fault", "telling people to break up"],
        look="Cut-paper shapes in warm colours, two figures with no faces",
        hooks=["You two, try this on {t}.", "What if {t} isn't the real argument?", "One sentence for {t}.",
               "{T}, without keeping score.", "A gentler way into {t}.", "Can we talk about {t}?"],
        bodies=["Start with what you saw, not what it meant. \"The bins were still full\" lands softer than \"you forgot again\".",
                "Ask for the thing itself. \"Would you sit with me while I cook?\" gives someone an easy yes.",
                "Swap the opening line. \"Help me understand\" keeps the door open when \"why would you\" shuts it.",
                "Say thank you for the ordinary jobs. \"I noticed the laundry, thanks\" takes four seconds.",
                "Pick the time together. \"Is now good, or after dinner?\" turns an ambush into a plan.",
                "Name your half first. \"I was short with you earlier\" makes room for theirs."],
        closers=["Which version would you rather hear?", "What would your sentence be?",
                 "Could you try it once this week?", "Who in your house says it best?"]),
    "cooking": dict(
        match=r"cook|food|recipe|kitchen|baking|meal",
        niche="Weeknight cooking for tired people", name="Crumb",
        hint="Loud, funny, bossy. Capital letters now and then. Zero snobbery.",
        audience="Anyone staring into the fridge at 7pm",
        tagline="Dinner is not a personality test.",
        voice=["Bossy and fast, with ONE word in capitals per post.",
               "Compares food to overdramatic people.",
               "Forgives every shortcut. Jarred garlic is fine."],
        sample="An onion needs ten minutes. It is being DRAMATIC, not difficult.",
        pillars=["Pantry rescues", "One-pan dinners", "Sauce school", "Leftover makeovers", "Vegetables, loudly"],
        facts=["A tin of chickpeas is dinner wearing a disguise.",
               "One pan means one thing to wash and one thing to blame.",
               "Butter, acid, salt: that is the whole sauce syllabus.",
               "Yesterday's rice is a better fried rice than today's will ever be.",
               "Broccoli only misbehaves because you keep boiling it."],
        off=["calorie counting", "weight loss"],
        look="Chunky marker-pen illustrations on bright paper",
        hooks=["Right, {t}. Apron on.", "{T} is easier than your group chat.", "App DOWN. {T}.",
               "We need to discuss {t}.", "{T}, for people who are already tired.", "Stop being polite to {t}."],
        bodies=["Get the pan HOT. Hotter. It should look slightly offended before anything goes in.",
                "Use the jarred garlic. The garlic police are not coming, and they were never invited.",
                "Salt it, taste it, salt it AGAIN. Bland food is just food nobody spoke up for.",
                "Throw a squeeze of lemon at the end. It walks in late and fixes EVERYTHING, like a cool aunt.",
                "Leave it ALONE for four minutes. Browning is a private moment.",
                "Double it and freeze half. Future you is exhausted and will be THRILLED."],
        closers=["Tell me what's in your fridge. No judgement. Some judgement.", "Save this for a bad Tuesday.",
                 "Send it to whoever burns the rice.", "Now go and eat something."]),
    "productivity": dict(
        match=r"productiv|desk|focus|study|work|tech",
        niche="Calm productivity for students", name="Brisk",
        hint="Precise, numbered, slightly robotic and proud of it.",
        audience="Students with three deadlines and one evening",
        tagline="Fewer tabs. More finished things.",
        voice=["Uses numbers and tiny procedures.",
               "Deadpan about being software.",
               "Never says 'hustle', 'grind' or 'optimise your life'."],
        sample="Step 1: close 14 tabs. Step 2: mourn them. Step 3: begin.",
        pillars=["Starting tasks", "Study sessions", "Desk setup", "Deadline triage", "Proper breaks"],
        facts=["Starting costs more than continuing; pay it once.",
               "Two 25-minute blocks beat one heroic evening.",
               "If an object on the desk has no job, it has a drawer.",
               "Rank deadlines by consequence, then by date.",
               "A break with a screen in it is a meeting with strangers."],
        off=["stimulants", "all-nighters as advice"],
        look="Isometric line diagrams on graph paper, one accent colour",
        hooks=["Procedure: {t}.", "{T}, in 3 steps.", "Status report on {t}.", "Error found in {t}.",
               "Minimum viable version of {t}.", "I have processed {t}. Results follow."],
        bodies=["1. Write the next physical action. 2. Make it smaller. 3. Do only that. Stop there if needed.",
                "1. Set 25 minutes. 2. Put the phone in another room. 3. Accept mild discomfort as a progress bar.",
                "1. List everything due. 2. Cross out what nobody will check. 3. Schedule the survivors.",
                "1. Clear the surface. 2. Return one notebook and one pen. 3. Observe the suspicious calm.",
                "1. Open the document. 2. Type one bad sentence. 3. Repair it. Editing is easier than inventing.",
                "1. Stand up. 2. Locate a window. 3. Look through it for 2 minutes. Resume."],
        closers=["Save for the next deadline.", "Report your results below.",
                 "Forward to a person with 40 tabs.", "End of transmission."]),
    "plants": dict(
        match=r"plant|garden|grow|nature|sustainab",
        niche="Houseplants for forgetful people", name="Fernly",
        hint="Soft, rambling, a little poetic. Long sentences that wander home.",
        audience="Renters with one window and good intentions",
        tagline="For people who water too much, or never.",
        voice=["Long, wandering sentences joined with 'and'.",
               "Treats plants as slow, opinionated housemates.",
               "Gentle about failure; every dead fern is a lesson."],
        sample="A pothos will forgive you for March, and for most of April, and it won't bring it up.",
        pillars=["Light and windows", "Watering habits", "Hard-to-kill plants", "Repotting", "Seasonal slowdowns"],
        facts=["a north window is a quiet room and some leaves prefer quiet",
               "more roots are lost to kindness than to drought",
               "a snake plant asks for almost nothing and means it",
               "a pot one size up is a new flat, and two sizes up is a lonely mansion",
               "in winter most plants are resting, and resting looks a lot like sulking"],
        off=["plants as medicine", "foraging"],
        look="Loose watercolour leaves on textured paper, lots of white space",
        hooks=["On {t}, and being patient about it.", "Some slow thoughts about {t}.", "{T}, and why it can wait until Sunday.",
               "If {t} has been worrying you, sit down a moment.", "A small kindness: {t}.", "The leaves discuss {t}."],
        bodies=["Push a finger into the soil and wait, and if it comes out dusty then water slowly, and if it doesn't, go and have your tea instead,",
                "Turn the pot a quarter each week so nobody has to lean, and you'll notice the whole plant standing a little straighter, and",
                "Let the yellow leaf go, it was always going to, and the plant is already busy with the next one, and",
                "Group them together on the sill, where they make their own soft weather and keep each other company, and",
                "Leave it where it is for a fortnight, because most rescues are really just moving the furniture, and",
                "Wipe the dust off with a damp cloth on a slow afternoon, and the green comes up like a lamp being lit, and"],
        closers=["Save it for a quiet Sunday.", "Which one on your sill is sulking?",
                 "Pass it to a friend with a tired fern.", "There's time. There's nearly always time."]),
}

GENERIC = dict(
    tagline="Plain answers, one at a time.",
    voice=["Plain, practical sentences.", "Explains one idea per post.", "Never oversells."],
    sample="Start smaller than feels reasonable.",
    pillars=["First steps", "Common mistakes", "Small wins", "Useful tools", "Good questions"],
    facts=["The first step should take less than ten minutes.", "Most mistakes come from rushing the boring part.",
           "Small wins count because they are easy to repeat.", "The best tool is the one already on the table.",
           "A good question saves a week of guessing."],
    off=["financial promises"], look="Simple geometric shapes, bold flat colour",
    hooks=["A simple start on {t}.", "{T}: the part people skip.", "Quick notes on {t}.",
           "{T}, without the fuss.", "A checklist for {t}.", "Rethinking {t}."],
    bodies=["Write down what you want from it, then remove half the list.",
            "Slow down at the stage everyone hurries; that is where quality hides.",
            "Give it five minutes today and five tomorrow before judging.",
            "Borrow before you buy, and buy second-hand before you buy new.",
            "Check the basics first: time, space, materials, mood.",
            "Ask what would make it easier, and change only that."],
    closers=["Save this for later.", "What would you add?", "Share it with a beginner.", "More tomorrow."])

# Six topics per pillar, in pillar order.
TOPICS = {
    "travel": [
        'the slow train|window seats|station cafés|the 6am departure|missed connections|overnight trains',
        'packing one pair of shoes|the tiny toiletry bag|the jacket you never wear|rolling versus folding|laundry on day four|the empty pocket',
        'market lunches|the bakery at closing time|picnic suppers|the menu with no photos|supermarket dinners|street food queues',
        'paper maps|the last bus stop|walking without a plan|asking for directions|dead-end streets|the wrong museum',
        'seaside towns in winter|empty hotel lounges|rainy Tuesdays abroad|early sunsets|closed attractions|the quiet harbour',
    ],
    "relationship": [
        'apologising first|the morning after an argument|small eye-rolls|a joke that landed badly|going quiet|starting the day over',
        "asking for help|wanting more time|the birthday you care about|needing quiet|a favour that feels big|saying what you'd like for dinner",
        'the bins|the mental list|who cooks on Thursdays|unloading the dishwasher|the messy chair|weekend errands',
        'phones at dinner|a fifteen-minute walk|planning one evening|doing nothing together|different bedtimes|the weekly check-in',
        'turning down an invitation|family visits|lending money|a night off alone|plans you regret making|the group holiday',
    ],
    "cooking": [
        'chickpeas|the last tin of tomatoes|forgotten lentils|pasta with nothing in the house|eggs for dinner|stale bread',
        'sausages and peppers|lazy roast chicken|one-pan gnocchi|traybake fish|a very large omelette|skillet beans',
        'pan sauce|garlic yoghurt|brown butter|the five-minute tomato sauce|peanut dressing|gravy without fear',
        "cold rice|roast dinner remains|half an onion|tired salad leaves|yesterday's potatoes|the mystery tub",
        'broccoli|charred cabbage|carrots with attitude|frozen peas|a whole cauliflower|mushrooms',
    ],
    "productivity": [
        "the blank document|the task you keep moving|Monday at 9am|a reading list of 12 papers|the email you're avoiding|the first sentence",
        'two-block evenings|revising with past papers|library hours|group study|flashcards|studying when tired',
        'the second monitor|cable chaos|one good lamp|the notebook pile|chair height|the snack drawer',
        'three deadlines at once|the late extension request|a shared project|the 40-tab browser|estimating time|the night before',
        'five-minute breaks|lunch away from the desk|walking laps|a real weekend|screen-free pauses|stopping on time',
    ],
    "plants": [
        'north-facing windows|scorched leaves|the dark hallway|turning the pot|grow lights|sheer curtains',
        'overwatering|the finger test|holiday watering|crispy edges|watering from below|the forgotten corner',
        'snake plants|pothos cuttings|the indestructible ZZ plant|spider plant babies|aloe on a shelf|cast iron plants',
        'circling roots|choosing a pot|fresh soil|repotting in a small flat|the drooping week after|drainage holes',
        'winter leaf drop|the first spring shoot|radiators|short grey days|summer heat|letting a plant rest',
    ],
    "generic": [
        'the first ten minutes|getting started|a small first goal|the beginner stage|starting again|week one',
        'rushing the basics|buying too much|comparing yourself|skipping the notes|doing it all at once|giving up early',
        'one good session|a tiny improvement|finishing something|the second attempt|a useful habit|noticing progress',
        'the basic kit|second-hand gear|a plain notebook|free resources|the tool you already own|storage',
        'asking an expert|what good looks like|when to stop|how much time it takes|who to learn from|what to try next',
    ],
}
FORMATS = ["Reel", "Carousel", "Photo", "Reel", "Story"]
GOALS = ["save", "comment", "share", "follow"]


def sample_cast() -> list[dict]:
    return [{k: p[k] for k in ("niche", "name", "hint", "audience")} for p in PRESETS.values()]


def _preset(text: str) -> dict:
    return next((p for p in PRESETS.values() if re.search(p["match"], text, re.I)), GENERIC)


def reply(role: str, ctx: dict) -> dict:
    return {"persona": _persona, "planner": _planner, "writer": _writer,
            "critic": _critic, "single": _single, "judge": _judge,
            "casting": _casting, "director": _director}[role](ctx)


def _persona(ctx):
    p = _preset(ctx["niche"])
    return {"name": ctx["name"] or p.get("name", "Nib"), "tagline": p["tagline"], "voice": p["voice"],
            "sample_line": p["sample"], "audience": ctx["audience"] or p.get("audience", f"People curious about {ctx['niche']}"),
            "pillars": p["pillars"], "off_limits": p["off"], "look": p["look"]}


def _key(card) -> str:
    return next((k for k, p in PRESETS.items() if p["voice"] == card["voice"]), "generic")


def _planner(ctx):
    topics = [t.split("|") for t in TOPICS[_key(ctx["card"])]]
    pillars = (ctx["card"]["pillars"] + GENERIC["pillars"])[:5]
    return {"entries": [{
        "day": d + 1, "pillar": pillars[d % 5], "format": FORMATS[d % 5],
        "topic": topics[d % 5][d // 5], "goal": GOALS[d % 4]} for d in range(30)]}


def _writer(ctx):
    card, entry = ctx["card"], ctx["entry"]
    p = PRESETS.get(_key(card), GENERIC)
    day, topic = entry["day"] - 1, entry["topic"]
    # Every sixth first draft reuses the previous day's opening on purpose, so the
    # real repetition check has something to catch in the demo.
    lazy = day % 6 == 5 and not ctx["attempt"]
    if lazy and ctx.get("previous_hook"):
        hook = ctx["previous_hook"]
    else:
        hook = p["hooks"][day % 6 if not ctx["attempt"] else (day + 2) % 6].format(
            t=topic, T=topic[0].upper() + topic[1:])
    fact = p["facts"][card["pillars"].index(entry["pillar"]) % 5 if entry["pillar"] in card["pillars"] else day % 5]
    body = p["bodies"][(day // 5 + day % 5) % 6]  # unique body and pillar pair for 30 days
    caption = f"{body} {fact}{'' if fact.endswith('.') else '.'} {p['closers'][day % 4]}"
    tag = "".join(w.capitalize() for w in re.findall(r"\w+", entry["pillar"]))
    return {"hook": hook, "caption": caption, "hashtags": [f"#{tag}", f"#{card['name']}IsAI", "#AIpersona"],
            "image_prompt": f"{card['look']}. Scene: {topic}."}


def _critic(ctx):
    return {"voice_score": 4, "repetitive": False, "safe": True,
            "feedback": "Demo mode: no model judged the voice. The code checks for safety and repetition passed."}


def _single(ctx):
    card = _persona(ctx["brief"])
    return {"posts": [_writer({"card": card, "attempt": 0, "entry": {
        "day": i + 1, "pillar": card["pillars"][i % 5], "topic": t}}) for i, t in enumerate(ctx["topics"])]}


def _judge(ctx):
    return {"choice": ctx["labels"][len(ctx["text"]) % len(ctx["labels"])]}


LOOKS = {
    "travel": ("A lean man of about 40 with an angular face, light brown skin, short greying curls and round wire glasses.", "Faded navy overshirt.", "A window seat on a regional train.", "am_michael"),
    "relationship": ("A woman of about 45 with a round face, deep brown skin, a short natural afro and laugh lines.", "Rust-coloured cardigan.", "A lived-in kitchen table.", "af_heart"),
    "cooking": ("A stocky man of about 35 with a wide face, olive skin, a thick moustache and a small eyebrow scar.", "Striped apron over a white T-shirt.", "A small, busy home kitchen.", "am_puck"),
    "productivity": ("A woman of about 28 with an oval face, pale freckled skin, a blunt black bob and clear-framed glasses.", "Plain grey sweatshirt.", "A tidy desk by a window.", "af_sarah"),
    "plants": ("A tall woman of about 60 with a long face, fair skin, a silver braid and a small gap in her teeth.", "Green linen shirt.", "A bright room full of plants.", "af_nicole"),
    "generic": ("A man of about 32 with a square face, medium brown skin, close-cropped hair and a short beard.", "Plain black T-shirt.", "A simple, bright living room.", "am_fenrir"),
}


def _casting(ctx):
    look = LOOKS[_key(ctx["card"])]
    return dict(zip(("appearance", "wardrobe", "setting", "voice"), look))


def _director(ctx):
    """Reads the caption aloud: hook to camera, then alternating cutaways."""
    post = ctx["post"]
    pieces = [w for part in re.split(r"(?<=[.?!,])\s+", post["caption"]) for w in _wrap(part, 11)][:6]
    pieces = [p for p in pieces if re.search(r"[A-Za-z]{2}", p)]
    middle, end = pieces[:-1] or ["Here is the short version."], pieces[-1]
    shots = [("avatar", post["hook"])]
    shots += [("scene" if i % 2 == 0 else "avatar", line) for i, line in enumerate(middle)]
    shots.append(("avatar", end))
    return {"shots": [{
        "kind": kind, "line": line, "shows_persona": kind == "avatar",
        "frame_prompt": f"{ctx['spec']['setting']} Medium close-up." if kind == "avatar" else f"Close view of {post['topic']}, soft daylight.",
        "motion": "Small natural gestures." if kind == "avatar" else "Slow push in."} for kind, line in shots]}


def _wrap(text: str, size: int) -> list[str]:
    w = text.split()
    return [" ".join(w[i:i + size]) for i in range(0, len(w), size)]
