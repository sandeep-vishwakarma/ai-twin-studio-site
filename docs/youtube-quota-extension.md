# YouTube API quota extension — answers for the form

Form: **YouTube API Services – Audit and Quota Extension Form**
(Google Cloud Console → APIs & Services → YouTube Data API v3 → Quotas → "Apply for higher quota",
or search "YouTube API Services Audit and Quota Extension Form").

Fill in the bracketed items yourself. Everything else can be pasted as-is.

---

**Organization / developer name:** [Your name — Sandeep Vishwakarma]
**Contact email:** mysocialsiteincome@gmail.com
**Google Cloud project ID:** ai-twin-studio-518721
**Google Cloud project number:** 20100152160
**Privacy policy URL:** https://sandeep-vishwakarma.github.io/ai-twin-studio-site/site/privacy.html
**Website:** https://sandeep-vishwakarma.github.io/ai-twin-studio-site/site/
**Terms of service URL:** https://sandeep-vishwakarma.github.io/ai-twin-studio-site/site/terms.html

**Is the API client public or internal?** Internal. It is a private desktop tool that runs on the owner's
own computer. It has no public users and no sign-up. It is used only by the owner to publish to their own
YouTube channels.

**Which channels does it act on?** Only channels owned by mysocialsiteincome@gmail.com (10 Brand Account
channels). Each one is authorised separately by the owner through Google OAuth:
- Tech Jugad India (@techjugad-in)
- Cyber Kavach (@CyberKavach-india)
- Vigyan Rahasya (@vigyanrahasya-in)
- Auto Junction (@autojunction-in)
- Vyapar Pulse (@VyaparPulse)
- Paisa Gyan (@PaisaGyan-in)
- Yojana Mitra (@YojanaMitra-in)
- Cinema Decode (@cinema-decode-in)
- Daily News World (@daily-news-world-in)
- Daily Stories (@dailyStories.latest)

**What does the app do? (use case)**
The owner produces short educational videos in Hindi (AI tools, cyber-safety awareness, science,
automobiles, business case studies, personal-finance basics, government-scheme information, cinema
commentary, world-affairs explainers) and English animated stories. The narration is an AI voice model
made from the owner's own voice recordings. The tool:
1. Researches what topics are trending, using public video metadata (titles, view counts, publish dates).
2. Checks facts for each topic against public news and Wikipedia articles, and cites the sources in the
   video description.
3. Helps the owner write and produce original videos.
4. Uploads the videos the owner approves to the owner's own channels, and shows their view, like and
   comment counts to the owner.

It never uploads to anyone else's channel. It does not comment, like, subscribe or interact with other
users. It does not download or re-upload other creators' videos.

**API methods used and why**

| Method | Purpose | Approx. units/day |
|---|---|---|
| videos.insert | Upload the owner's finished videos to the owner's channels (11–12 per day now, up to 22 planned, across 10 channels) | 17,600–35,200 |
| thumbnails.set | Custom thumbnail for long videos (a few per week) | <100 |
| videos.update | Edit titles or descriptions of the owner's own videos | <50 |
| videos.list (id, statistics/status) | Statistics and upload status of the owner's own videos; metadata of public trending videos | ~200 |
| videos.list (chart=mostPopular, IN) | Trending topics in the channels' categories | ~20 |
| search.list | Topic research: recent popular videos for each channel's niche keywords | ~1,000–2,000 |
| channels.list / playlistItems.list | The owner's own channels; recent uploads of a few public benchmark channels per niche | ~200 |

**How much quota do you need?** **40,000 units per day.**

**Why:** One upload costs about 1,600 units, so the default 10,000 units allows only about 5 uploads a day
across all 10 channels. In the last three days the tool used 7,400–9,650 units a day and approved videos
had to wait for the next day's reset. The current schedule is 1 Short per channel per day (2 on Tech Jugad
India) plus 1 long video a week, which is 11–12 uploads a day (about 18,000–19,500 units). The planned
maximum is 2 Shorts per channel per day, about 22 uploads (35,200 units). Research reads add about
1,000–2,000 units. 40,000 units covers that with a small margin for retries. The tool spaces uploads out
(at least 3 hours between uploads on the same channel), counts its own daily usage, and stops before the
limit; videos that don't fit wait for the next day.

**Data storage and handling**
- All data is stored only on the owner's computer (a local SQLite database). It is never sold or shared,
  and never sent to any third party.
- Data about the owner's own videos (IDs, titles, statistics) is kept so the owner can see performance.
- Metadata of other creators' public videos (used only for topic research) is deleted automatically after
  at most 30 days. The tool never stores other creators' video or audio files.
- OAuth tokens are stored locally with owner-only file permissions. The owner can revoke access at any
  time at https://myaccount.google.com/permissions.

**Content and policy compliance**
- Every upload is created by the owner's tool and **approved by the owner** before or at publish time. For
  most channels the owner has a review window and can reject a video; sensitive niches (finance,
  government schemes, cinema, world affairs) require the owner's explicit approval for every video.
- Videos are original. Narration is an AI voice made from the owner's own recordings, so **every upload
  sets `containsSyntheticMedia = true`** (YouTube's altered or synthetic content label). Visuals are
  licensed stock footage (Pixabay licence), freely licensed photos with attribution, slides and charts
  drawn by the tool, or illustrations generated for the video.
- Numbers and facts in scripts are checked against the researched sources before production; a video
  whose claims can't be backed is cut down or dropped. Finance videos carry a "not financial advice"
  notice and government-scheme videos a "not affiliated with the government" notice.
- No channel is set as made for kids.
- Built-in content checks block material that targets children, violence, nudity, illegal activity,
  scams, financial advice and misinformation, and stop near-duplicate videos between the channels.

**Screenshots / screencast (if asked):** Attach screenshots of the portal (http://127.0.0.1:8100): the
Channels page, the Production line, a video's detail page and the Settings page. If they ask for a
screencast, record a 1–2 minute screen recording: sign in with OAuth, approve a video on Telegram, and the
upload appearing on the channel.
