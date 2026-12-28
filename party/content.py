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

# Two of Us: one picks their own answer out of four, the others guess it.
ABOUT_US = [
    ('Tea or coffee on a slow morning?', ['Tea', 'Coffee', 'Hot chocolate', 'Just water']),
    ('What would you order for dinner tonight if anything was possible?', ['Sushi', 'Pizza', 'A home-cooked classic', 'Something spicy']),
    ('Which season is your favourite?', ['Spring', 'Summer', 'Autumn', 'Winter']),
    ('What is the first thing you want when you are ill?', ['Sleep', 'Something warm to drink', 'Company', 'To be left alone']),
    ('Which film would you put on right now?', ['A comedy', 'Something animated', 'A thriller', 'A comfort rewatch']),
    ('If we could leave tomorrow, where would you go?', ['A warm beach', 'Japan', 'A cabin in the mountains', 'A big city']),
    ('What is the funniest thing the cat does?', ['The zoomies', 'Odd sleeping poses', 'Talking back', 'Knocking things down']),
    ('What is your comfort food?', ['Pasta', 'Soup', 'Sweets', 'Toast or a sandwich']),
    ('Which chore do you like least?', ['Dishes', 'Laundry', 'Vacuuming', 'Cleaning the bathroom']),
    ('What would you buy first with a lottery win?', ['A home', 'A long trip', 'Gadgets or gear', 'Nothing, save it']),
    ('Sea, mountains, forest or city?', ['Sea', 'Mountains', 'Forest', 'City']),
    ('Which animal would you be for a day?', ['A cat', 'A bird', 'A dolphin', 'A bear']),
    ('Which kind of music gets stuck in your head most?', ['Pop', 'Film and game music', 'Classical', 'Whatever played last']),
    ('What is your favourite kind of sweet?', ['Chocolate', 'Liquorice', 'Sour sweets', 'Pastries']),
    ('What time would you get up if nothing was planned?', ['Before 8', '8 to 10', '10 to 12', 'After noon']),
    ('Which job would you try for a week?', ['Chef', 'Vet', 'Astronaut', 'Lighthouse keeper']),
    ('What annoys you most in a supermarket?', ['Queues', 'Crowded aisles', 'Things that moved', 'Self checkout']),
    ('Cook, clean up or order in?', ['Cook', 'Clean up', 'Order in', 'Eat cereal']),
    ('What did you play with most as a child?', ['Building bricks', 'Dolls or figures', 'Video games', 'Being outside']),
    ('Which superpower would you pick?', ['Flying', 'Teleporting', 'Reading minds', 'Stopping time']),
    ('What is the best smell there is?', ['Fresh bread', 'Coffee', 'Rain', 'Clean sheets']),
    ('Which room at home do you like most?', ['Living room', 'Bedroom', 'Kitchen', 'Bathroom']),
    ('What would you never eat on a pizza?', ['Pineapple', 'Anchovies', 'Olives', 'Mushrooms']),
    ('Early flight or late flight?', ['Very early', 'Mid morning', 'Evening', 'Take the train']),
    ('Which of these makes a perfect day?', ['Doing nothing', 'A long walk', 'Making something', 'Seeing friends']),
    ('What would you name a second cat?', ['A food', 'A human name', 'Something grand', 'Something silly']),
    ('What is the first thing you open in the morning?', ['Messages', 'News', 'Social media', 'The curtains']),
    ('Which holiday food could you eat all year?', ['Meatballs', 'Saffron buns', 'Ham', 'Sweets']),
    ('What would you do with a free Friday?', ['Sleep in', 'A day trip', 'A project', 'Games or films']),
    ('Which smell takes you back to childhood?', ['Baking', 'Sunscreen', 'Cut grass', 'A wood fire']),
    ('Beach holiday or city break?', ['Beach', 'City', 'Nature', 'Stay at home']),
    ('What would you cook to impress someone?', ['Risotto', 'A roast', 'A dessert', 'Order something good']),
    ('What kind of film makes you cry?', ['A sad animal', 'A love story', 'A family story', 'Films do not get me']),
    ('What is the thing you lose most often?', ['Keys', 'Phone', 'Headphones', 'Patience']),
    ('Sweet or salty at the cinema?', ['Sweet', 'Salty', 'Both', 'Nothing']),
    ('Where would you live if money did not matter?', ['A flat in a big city', 'A house by the sea', 'A farm in the country', 'A cabin in the woods']),
    ('What did you collect as a child?', ['Stones or shells', 'Cards', 'Toys', 'Nothing']),
    ('Which skill would you like to wake up with?', ['A language', 'An instrument', 'Drawing', 'Fixing anything']),
    ('What is your favourite way to get warm?', ['A blanket', 'A hot shower', 'A hot drink', 'Another person']),
    ('Window seat or aisle?', ['Window', 'Aisle', 'Either', 'Middle, on purpose']),
    ('Which drink do you order at a bar?', ['Beer or cider', 'Wine', 'A cocktail', 'Something without alcohol']),
    ('Which game would you pick tonight?', ['A card game', 'A board game', 'A video game', 'A quiz']),
    ('Which animal would you least like to meet?', ['Spider', 'Snake', 'Shark', 'Wasp']),
    ('Which would be your walk-on song?', ['A rock anthem', 'A pop hit', 'A film theme', 'Something ridiculous']),
    ('What is the best thing about our home?', ['The cosiness', 'The kitchen', 'The light', 'The company']),
    ('What would you do first on a trip to Japan?', ['Eat everything', 'See temples', 'Shop in Tokyo', 'Visit a cat cafe']),
    ('When do you prefer to shower?', ['Morning', 'Evening', 'Both', 'After exercise']),
    ('What is your favourite ice cream flavour?', ['Vanilla', 'Chocolate', 'Fruit or sorbet', 'Liquorice or something odd']),
    ('Which weekday do you like least?', ['Monday', 'Tuesday', 'Wednesday', 'Sunday evening']),
    ('What is the last thing you do before sleeping?', ['Look at the phone', 'Read', 'Talk', 'Set the alarm']),
    ('Which time would you visit?', ['Ancient Egypt', 'The Middle Ages', 'The 1960s', 'A hundred years ahead']),
    ('What are you most likely to say when tired?', ['Five more minutes', 'I am not tired', 'What?', 'Carry me']),
    ('What would you take to a desert island?', ['A knife', 'A book', 'A mattress', 'A radio']),
    ('Which house pet would you add?', ['Another cat', 'A dog', 'Fish', 'No more pets']),
]
