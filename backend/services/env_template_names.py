"""Fix #361: single list of file names that a repo uses as the sample for its real `.env`.

Evidence (Nerimity/nerimity-server, trial log 196e13f line 76-77): the repo ships `template.env` (DEV_MODE, DATABASE_URL, ...)
and no `.env.example`; `prisma.config.ts:11` reads `env('DATABASE_URL')`, so `prisma generate` died with
`PrismaConfigEnvError: Cannot resolve environment variable: DATABASE_URL` and the app never started. Only the three
dot-prefixed names were known. These suffix/prefix variants are the same convention (sample file next to the real file);
the content is copied as-is, nothing is invented. The order is the lookup priority: the dot-prefixed names stay first.
"""

ENV_TEMPLATE_FILES = (
    ".env.example", ".env.sample", ".env.template",
    "template.env", "example.env", "sample.env",
    "env.example", "env.sample", "env.template",
)
