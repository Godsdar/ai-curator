# Can this be sold

Checked on 29 December 2026. This is desk research: no school was asked, nobody has bought or tried the product. Every price below comes from a public page. What is an estimate or a guess says so.

## Short answer

- **Yes, as a paid pilot for one course, not as a subscription service.** The buyer is a school with 100 to 500 active students that already pays a curator.
- **The size in the original task, 1 to 3 teachers, is the weakest market.** With 50 students the saved time is worth less than the support costs.
- **The idea is not new.** Several Russian course platforms already check homework with AI. The product can differ in trust: links to the lesson, an honest refusal, and a teacher who confirms every review.
- **Demand is not proven.** The next step is ten conversations with schools, not more code.

## What schools can buy already

| Product | Price | What it does |
|---|---|---|
| [Антитренинги](https://antitreningi.ru/) | 5,175 ₽ a month for 100 students | A course platform with AI homework checks, 20 to 50 AI requests a month |
| [MIVA](https://miva.pw/pricing.html) | 4,990 ₽ a month for 1,000 checks | Homework checks, the teacher confirms |
| [School-master with SM.AI](https://school-master.ru/extensions/ai) | 120,000 ₽ once, AI for 55,000 ₽ more | A platform on the school's own hosting, an AI assistant with external models. The closest relative of this project |
| [Vakas](https://vakas.ru/avtomatizaciya-onlayn-shkol/) | 15,000 ₽ for a connection, support from 10,000 ₽ a month | Contractors who connect schools' services |

Two consequences:

- The price to beat for homework is about 5 ₽ per check.
- Nobody was found who sells all of it together with a model on the school's own server. That may be a gap, or a sign that nobody has asked for it.

## What the saved time is worth

An estimate. No real school has confirmed the inputs.

| Active students | Answers to questions | Homework | Together, a month |
|---|---|---|---|
| 50 | 2,000 ₽ | 4,400 to 7,400 ₽ | 6,400 to 9,400 ₽ |
| 100 | 3,900 ₽ | 8,900 to 14,800 ₽ | 12,800 to 18,700 ₽ |
| 300 | 11,800 ₽ | 26,600 to 44,300 ₽ | 38,400 to 56,100 ₽ |

- An hour of a curator costs 281 ₽: 45,000 ₽ a month for 160 hours, from vacancies.
- Three questions per student a month, four minutes each, 70% closed by the AI. These are the assumptions of [a seller of such systems](https://termosbespalova.ru/blog/ii-kurator-dlya-onlayn-shkoly/).
- Checking takes 3.5 hours a day for 70 students, from [a secondary source](https://og1.ru/polza/kurator-v-onlajn-shkole-kto-eto-chto-delaet-i-chem-otlichaetsya-ot-tyutora) that names it as the upper value. That a draft saves 30 to 50% of it is a guess.

Homework is worth two to four times more than the chat. The analytics page shows how much of the draft the teacher keeps, so a pilot replaces the guess with a number.

## What to sell

**A pilot for one course: 60,000 ₽, three weeks, half in advance.** The result is a table of 50 real questions of the school: answered with the right link, refused, wrong. If the threshold agreed beforehand is not met, the second half is not paid.

**Then support from 10,000 ₽ a month.** Together with the pilot spread over a year that is 15,000 ₽ a month, which pays off from about 80 to 120 active students.

Other options and why they come later:

| Option | Why not first |
|---|---|
| Subscription, 2,000 to 5,000 ₽ a month | Needs many schools in one installation, billing and round-the-clock support. MIVA and the platforms are already there |
| Connecting AI to GetCourse and similar platforms | Honest contract work, but almost nothing of this product is used |
| Selling the engine to a platform | The longest sale, and a platform can build its own |

## Where

| | Kazakhstan | Russia |
|---|---|---|
| Claude | [Supported](https://platform.claude.com/docs/en/api/supported-regions) | Not on the list, so it cannot be offered |
| Local model | Works | Works |
| Russian cloud model | A transfer of data abroad, like Claude | The natural choice, but there is no adapter for one yet |
| Students' data | Must be stored in the country | Must be stored in the country |

Kazakhstan comes first. In Russia the product can be sold today only with the local model, and a rented server with a suitable graphics card costs [51,000 to 58,500 ₽ a month](https://selectel.ru/services/gpu/), more than a curator. The local mode makes sense for a school that already has such a computer.

An adapter for a Russian cloud model is one class behind the existing provider interface (decision D11). It needs an account and a key.

This is a reading of public texts, not legal advice. Before the first contract a lawyer should look at the transfer of texts abroad, the contract between the school and the developer, and the consent of parents of minors.

## Why a careful owner would choose it

On 19 December 2026 [RIA reported](https://ria.ru/20261219/sud-2139686069.html) that a court ordered the owner of an online school to pay about 98,700 ₽, because a student who had paid for a personal mentor got answers from ChatGPT. The owner did not come to the hearing.

The product is built against exactly that:

- the page says that an AI answers;
- a student gets a review only after a teacher has confirmed it;
- every answer has a link to the lesson, and without one the question goes to a person.

## What is missing for a first customer

| Gap | State |
|---|---|
| Students added one by one | Done: a list of up to 200 at once |
| Video lessons | Done for lessons with subtitles, SRT or VTT. Speech is not recognised |
| The page does not say it is an AI | Done |
| Real Claude, a real Bitrix24, a real Telegram bot | Written and tested against imitations. Each needs an account of the school |
| A way in from the school's platform | Missing. Students need a separate account |
| A Russian cloud model | Missing |
| Letters with a link to set a password | Missing. The administrator hands passwords over |
| Deleting a student's data on request | Missing. An account can only be blocked |
| Texts of consents and a contract | Missing, needs a lawyer |

## Two weeks without spending money

1. Make a list of 20 schools with written homework and at least 100 students. A school that is hiring a curator right now shows both the need and the budget.
2. Ask about the last group of students: how many questions, who answered, how long it took. Do not start with a demonstration.
3. Ask those who are interested for one module and 50 past questions without names. Run them on the local model and show the table.
4. Name the price and ask for a decision.

## When to stop

Decided beforehand, so that the results cannot be read as one likes. The thresholds are a judgement.

- Of 20 schools at least five talk, and none agrees to a paid pilot or gives materials. Then this stays a portfolio project.
- Three or more say that the AI in their platform is enough. Then connecting services is the better business.
- Curators spend less than 20 hours a month on questions and homework together. The support would cost more than it saves.
- On a school's own material more than 5 of 50 answers are wrong and have a confident link. Do not sell until that is fixed.
- Most schools have only video without subtitles. Then speech recognition comes first.
