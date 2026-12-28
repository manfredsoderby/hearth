"""Word decks and questions. Written for this app; edit freely. Keep them safe for a mixed party."""

# Fake Artist: (category, word). The category is shown to everyone, the word to everyone but the fake.
DRAWINGS = [
    ("Animal", w) for w in "giraffe octopus penguin hedgehog elephant snail crab owl kangaroo shark".split()
] + [
    ("Food", w) for w in "pizza banana pretzel sushi pancakes popcorn pineapple croissant".split()
] + [
    ("In the home", w) for w in "toaster umbrella lamp bathtub scissors kettle bicycle guitar".split()
] + [
    ("Place", w) for w in "lighthouse castle igloo airport beach volcano campsite library".split()
] + [
    ("Vehicle", w) for w in "submarine tractor helicopter sailboat rocket tram".split()
] + [
    ("Winter and New Year", w) for w in ("snowman", "fireworks", "champagne", "sled", "mitten", "clock at midnight", "party hat", "reindeer")
]

# Get to Know You: open questions that give answers worth guessing.
QUESTIONS = [
    "What was the best thing you ate this year?",
    "What did you do for the first time this year?",
    "What will you NOT be doing next year?",
    "What is your most useless talent?",
    "What was your first job, or your strangest one?",
    "Which song did you play far too much this year?",
    "What is a food you refuse to eat?",
    "What did you want to be when you were eight?",
    "What is the most impulsive thing you bought this year?",
    "If you could be somewhere else at midnight, where?",
    "What is a small thing that always makes your day better?",
    "What is your worst New Year's Eve memory, in a few words?",
    "Which film or series could you watch forever?",
    "What is something people are surprised to learn about you?",
    "What is your most irrational fear?",
    "What would the title of your year be, as a film?",
    "What is a hill you will die on?",
    "What is the last thing that made you laugh out loud?",
    "What is one thing you want to learn next year?",
    "What was your childhood nickname, or one you wish you had?",
    "What is your go-to karaoke song, even if you never sing it?",
    "What is the best present you have ever received?",
    "Which chore would you pay to never do again?",
    "What is your predicted headline for next year?",
]

# Fishbowl: offered when a player is out of ideas.
IDEAS = [
    "Santa Claus", "a sauna", "the Eiffel Tower", "a traffic jam", "Beyonce", "a hangover", "the Moon landing",
    "IKEA", "a unicycle", "Sherlock Holmes", "a midnight kiss", "an escalator", "Godzilla", "a yoga class",
    "Mona Lisa", "a sneeze", "Harry Potter", "a penalty kick", "a vacuum cleaner", "ABBA", "a tax return",
    "a snowball fight", "Darth Vader", "a job interview", "karaoke", "a mosquito", "the northern lights",
]

# Two of Us: answered by one about themselves, predicted by the other.
ABOUT_US = [
    "Tea or coffee on a slow morning?",
    "What would you order for dinner tonight if anything was possible?",
    "Which season is your favourite?",
    "What is the first thing you want when you are ill?",
    "Which film would you put on right now?",
    "If we could leave tomorrow, where would you go?",
    "What is the funniest thing the cat does?",
    "What is your comfort food?",
    "Which chore do you like least?",
    "What would you buy first with a lottery win?",
    "Sea, mountains, forest or city?",
    "Which animal would you be for a day?",
    "Which song gets stuck in your head most often?",
    "What is your favourite sweet?",
    "What time would you get up if nothing was planned?",
    "Which job would you try for a week?",
    "What annoys you most in a supermarket?",
    "Cook, clean up or order in?",
    "What was your favourite toy as a child?",
    "Which superpower would you pick?",
    "What is the best smell there is?",
    "Which room at home do you like most?",
    "What would you never eat on a pizza?",
    "Early flight or late flight?",
    "Which three words describe a perfect day?",
    "What would you name a second cat?",
    "What is the first app you open in the morning?",
    "Which holiday food could you eat all year?",
    "What would you do with a free Friday?",
    "Which smell takes you back to childhood?",
    "What is your least favourite word?",
    "Beach holiday or city break?",
    "What would you cook to impress someone?",
    "Which film always makes you cry?",
    "What is the thing you lose most often?",
    "Sweet or salty at the cinema?",
    "Which house would you live in if money did not matter?",
    "What did you collect as a child?",
    "Which skill would you like to wake up with?",
    "What is your favourite way to get warm?",
    "Window seat or aisle?",
    "Which drink do you order at a bar?",
    "What is your favourite board or card game?",
    "Which animal would you never want to meet?",
    "What would be your walk-on song?",
    "What is the best thing about our home?",
    "What would you do first on a trip to Japan?",
    "Shower in the morning or evening?",
    "What is your favourite ice cream flavour?",
    "Which weekday do you like least?",
    "What is the last thing you do before sleeping?",
    "Which historical time would you visit?",
    "What are you most likely to say when tired?",
    "What would you take to a desert island?",
]
