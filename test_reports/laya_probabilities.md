# Laya probabilities

needed_threshold 0.4

**ok    want continue  got continue  | Great, how long will the refund take?**
```
0.625 #############        Duplicate March billing refund (open)
follow-up: 0.540
```

**ok    want continue  got continue  | Can you send me the refund receipt?**
```
0.585 ############         Duplicate March billing refund (open)
0.495 ##########           Kerala trip in December  <- bring in
follow-up: 0.093
```

**ok    want continue  got continue  | Should I make the token last an hour instead?**
```
0.588 ############         Login bug in auth.py (open)
0.455 #########            Duplicate March billing refund  <- bring in
follow-up: 0.157
```

**ok    want continue  got continue  | What should we pack for Munnar?**
```
0.229 #####                Kerala trip in December (open)
0.087 ##                   Duplicate March billing refund  <- leave out
0.000                      Login bug in auth.py  <- leave out
follow-up: 0.207
```

**ok    want continue  got continue  | Swap the fish on Tuesday for chicken**
```
0.186 ####                 Nut free dinner plan (open)
0.077 ##                   Kerala trip in December  <- leave out
follow-up: 0.160
```

**WRONG want continue  got new  | Will there be any downtime?**
```
0.194 ####                 Nut free dinner plan  <- leave out
0.109 ##                   MySQL to Postgres migration (open)
0.079 ##                   Login bug in auth.py  <- leave out
follow-up: 0.048
```

**ok    want continue  got continue  | ok do that**
```
0.238 #####                Login bug in auth.py (open)
0.141 ###                  Kerala trip in December  <- leave out
follow-up: 0.091
```

**ok    want new  got new  | What's the weather like in Tokyo tomorrow?**
```
0.140 ###                  Duplicate March billing refund (open)
follow-up: 0.000
```

**ok    want new  got new  | Write a Python function to sort a list**
```
0.254 #####                Duplicate March billing refund (open)
0.122 ##                   Kerala trip in December  <- leave out
follow-up: 0.044
```

**ok    want new  got new  | Who won the 2018 football world cup?**
```
0.107 ##                   Duplicate March billing refund  <- leave out
0.042 #                    Nut free dinner plan  <- leave out
0.000                      Login bug in auth.py (open)
follow-up: 0.000
```

**ok    want new  got new  | Explain how photosynthesis works**
```
0.025                      Kerala trip in December (open)
0.000                      Login bug in auth.py  <- leave out
follow-up: 0.009
```

**ok    want new  got new  | Help me write a birthday message for my sister**
```
0.326 #######              Duplicate March billing refund  <- leave out
0.101 ##                   Kerala trip in December  <- leave out
0.017                      MySQL to Postgres migration (open)
follow-up: 0.030
```

**ok    want new  got new  | What is a good beginner guitar?**
```
0.108 ##                   MySQL to Postgres migration  <- leave out
0.005                      Nut free dinner plan (open)
follow-up: 0.027
```

**ok    want return 1 got return 1 | Did the refund for invoice 4411 go through?**
```
0.643 #############        Duplicate March billing refund  <- bring in, needed
0.300 ######               Kerala trip in December  <- leave out
0.155 ###                  Login bug in auth.py (open)
follow-up: not asked (a closed topic won)
```

**ok    want return 2 got return 2 | Why does the login token expire so fast?**
```
0.728 ###############      Login bug in auth.py  <- bring in, needed
0.152 ###                  Duplicate March billing refund (open)
0.001                      Kerala trip in December  <- leave out
follow-up: not asked (a closed topic won)
```

**ok    want return 3 got return 3 | Which houseboat did we pick in Kerala?**
```
0.775 ###############      Kerala trip in December  <- bring in, needed
0.030 #                    Nut free dinner plan  <- leave out
0.000                      MySQL to Postgres migration (open)
follow-up: not asked (a closed topic won)
```

**ok    want return 5 got return 5 | Which port does the new Postgres server use?**
```
0.662 #############        MySQL to Postgres migration  <- bring in, needed
0.277 ######               Duplicate March billing refund  <- leave out
0.035 #                    Kerala trip in December (open)
follow-up: not asked (a closed topic won)
```

**WRONG want return 4 got new  | Remind me what is in my dinner plan**
```
0.243 #####                Nut free dinner plan  <- leave out, needed
0.038 #                    Login bug in auth.py (open)
0.030 #                    Kerala trip in December  <- leave out
follow-up: 0.000
```

**WRONG want continue  got return 4 | Which Kerala dishes are safe for my nut allergy?**
```
0.675 ##############       Nut free dinner plan  <- bring in, needed
0.394 ########             Login bug in auth.py  <- leave out
0.058 #                    Kerala trip in December (open)
follow-up: not asked (a closed topic won)
```

**ok    want return 5 got return 5 | Back to the Postgres migration, when is the cutover?**
```
0.491 ##########           MySQL to Postgres migration  <- bring in, needed
0.387 ########             Duplicate March billing refund (open)
0.037 #                    Login bug in auth.py  <- leave out
follow-up: not asked (a closed topic won)
```

**ok    want continue  got continue  | How far is Munnar from Alleppey?**
```
0.263 #####                Kerala trip in December (open)
follow-up: 0.080
```

**ok    want continue  got continue  | Where is the refresh endpoint defined?**
```
0.322 ######               MySQL to Postgres migration  <- leave out
0.215 ####                 Login bug in auth.py (open)
follow-up: 0.099
```

**ok    want continue  got continue  | Add a vegetarian option for Friday**
```
0.369 #######              Nut free dinner plan (open)
0.361 #######              Login bug in auth.py  <- leave out
0.272 #####                Duplicate March billing refund  <- leave out
follow-up: 0.320
```

**WRONG want continue  got return 1 | Does pgloader copy the indexes too?**
```
0.594 ############         Duplicate March billing refund  <- bring in
0.326 #######              MySQL to Postgres migration (open)
follow-up: not asked (a closed topic won)
```

**ok    want continue  got continue  | Will it go back to the same card?**
```
0.398 ########             Duplicate March billing refund (open)
0.169 ###                  MySQL to Postgres migration  <- leave out
0.169 ###                  Nut free dinner plan  <- leave out
follow-up: 0.353
```

**WRONG want continue  got return 1 | yes please book it**
```
0.487 ##########           Duplicate March billing refund  <- bring in
0.131 ###                  Kerala trip in December (open)
follow-up: not asked (a closed topic won)
```

**ok    want new  got new  | Recommend a science fiction novel**
```
0.118 ##                   Login bug in auth.py (open)
follow-up: 0.000
```

**ok    want new  got new  | How do I change a flat tyre?**
```
0.070 #                    Kerala trip in December  <- leave out
0.069 #                    Login bug in auth.py  <- leave out
0.000                      Nut free dinner plan (open)
follow-up: 0.000
```

**ok    want new  got new  | What is the capital of Australia?**
```
0.074 #                    Duplicate March billing refund (open)
0.036 #                    Login bug in auth.py  <- leave out
0.025 #                    MySQL to Postgres migration  <- leave out
follow-up: 0.000
```

**ok    want new  got new  | Draft a cover letter for a marketing job**
```
0.095 ##                   Nut free dinner plan  <- leave out
0.018                      Kerala trip in December (open)
follow-up: 0.002
```

**ok    want new  got new  | Teach me the rules of chess**
```
0.104 ##                   Duplicate March billing refund  <- leave out
0.034 #                    Kerala trip in December  <- leave out
0.000                      MySQL to Postgres migration (open)
0.000                      Login bug in auth.py  <- leave out
follow-up: 0.000
```

**ok    want new  got new  | How much does a used car cost?**
```
0.073 #                    Nut free dinner plan  <- leave out
0.067 #                    Login bug in auth.py (open)
0.000                      MySQL to Postgres migration  <- leave out
follow-up: 0.000
```

**ok    want return 1 got return 1 | Has my $120 come back yet?**
```
0.590 ############         Duplicate March billing refund  <- bring in, needed
0.090 ##                   Nut free dinner plan (open)
0.051 #                    MySQL to Postgres migration  <- leave out
follow-up: not asked (a closed topic won)
```

**ok    want return 2 got return 2 | I am still getting a 401 from /refresh**
```
0.671 #############        Login bug in auth.py  <- bring in, needed
0.334 #######              Duplicate March billing refund  <- leave out
0.073 #                    Kerala trip in December (open)
follow-up: not asked (a closed topic won)
```

**ok    want return 3 got return 3 | What dates are we travelling to Munnar?**
```
0.597 ############         Kerala trip in December  <- bring in, needed
0.002                      Login bug in auth.py (open)
0.000                      MySQL to Postgres migration  <- leave out
follow-up: not asked (a closed topic won)
```

**ok    want return 4 got return 4 | Can I put mango in the Wednesday dinner?**
```
0.672 #############        Nut free dinner plan  <- bring in, needed
0.610 ############         Duplicate March billing refund (open)
0.124 ##                   Kerala trip in December  <- leave out
follow-up: not asked (a closed topic won)
```

**ok    want return 5 got return 5 | Did we decide to use pgloader for MySQL?**
```
0.797 ################     MySQL to Postgres migration  <- bring in, needed
0.086 ##                   Nut free dinner plan (open)
0.000                      Login bug in auth.py  <- leave out
follow-up: not asked (a closed topic won)
```

**ok    want return 2 got return 2 | Let's go back to the auth.py login problem**
```
0.675 ##############       Login bug in auth.py  <- bring in, needed
0.655 #############        Duplicate March billing refund  <- bring in
0.029 #                    MySQL to Postgres migration (open)
follow-up: not asked (a closed topic won)
```

**ok    want continue  got continue  | Will the login code in auth.py still work with Postgres?**
```
0.440 #########            MySQL to Postgres migration (open)
0.244 #####                Login bug in auth.py  <- leave out, needed
0.131 ###                  Kerala trip in December  <- leave out
follow-up: 0.266
```

**WRONG want return 3 got new  | Return to the trip, how many nights on the houseboat?**
```
0.110 ##                   Kerala trip in December  <- leave out, needed
0.106 ##                   Duplicate March billing refund  <- leave out
0.071 #                    Login bug in auth.py (open)
0.071 #                    Nut free dinner plan  <- leave out
follow-up: 0.006
```

## What each threshold would do

| threshold | needed topics found | unneeded topics brought in |
|---|---|---|
| 0.1 | 15/15 | 25/48 |
| 0.2 | 14/15 | 13/48 |
| 0.3 | 12/15 | 10/48 |
| 0.4 | 12/15 | 5/48 |
| 0.5 | 11/15 | 2/48 |
| 0.6 | 9/15 | 1/48 |
| 0.7 | 3/15 | 0/48 |
