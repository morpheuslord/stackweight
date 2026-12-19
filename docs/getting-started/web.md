# Web app (mock mode)

The web app is built but not connected to a server yet. In mock mode every screen runs on
a sample stack (a dating app on AWS) and is labelled "Mock data".

```sh
cd apps/web
pnpm install --frozen-lockfile
NEXT_PUBLIC_STACKWEIGHT_MOCK=1 pnpm dev
```

Sign in with any email and the password `correct horse battery staple`. An email that
starts with `totp@` gets the code step; the code is `246810`.

The design direction and tokens are described in `apps/web/DESIGN.md` in the repository.
