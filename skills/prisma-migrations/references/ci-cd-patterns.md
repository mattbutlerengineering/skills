# CI/CD Patterns for Prisma Migrations

This guide covers integrating Prisma Migrate into your CI/CD pipeline, with patterns for various platforms and deployment strategies.

## Core Principles

1. **Migrations run before application deployment** - The database schema must be ready before code that depends on it
2. **Use `migrate deploy` only** - Never use `migrate dev` in CI/CD
3. **Store secrets securely** - Database URLs should be in CI/CD secrets, not committed
4. **Run migrations once** - Avoid multiple instances racing to migrate

## GitHub Actions

### Basic Migration Workflow

```yaml
name: Deploy

on:
  push:
    branches: [main]

jobs:
  migrate:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v5

      - name: Setup Node.js
        uses: actions/setup-node@v5
        with:
          node-version: "20"
          cache: "npm"

      - name: Install dependencies
        run: npm ci

      - name: Apply database migrations
        run: npx prisma migrate deploy
        env:
          DATABASE_URL: ${{ secrets.DATABASE_URL }}

  deploy:
    needs: migrate # Wait for migrations to complete
    runs-on: ubuntu-latest
    steps:
      - name: Deploy application
        run: |
          # Your deployment commands here
```

### With Migration Status Check

```yaml
jobs:
  check-migrations:
    runs-on: ubuntu-latest
    outputs:
      pending: ${{ steps.check.outputs.pending }}
    steps:
      - uses: actions/checkout@v5
      - uses: actions/setup-node@v5
        with:
          node-version: "20"
          cache: "npm"
      - run: npm ci

      - name: Check pending migrations
        id: check
        run: |
          STATUS=$(npx prisma migrate status 2>&1) || true
          if echo "$STATUS" | grep -q "Database schema is up to date"; then
            echo "pending=false" >> $GITHUB_OUTPUT
          else
            echo "pending=true" >> $GITHUB_OUTPUT
          fi
        env:
          DATABASE_URL: ${{ secrets.DATABASE_URL }}

  migrate:
    needs: check-migrations
    if: needs.check-migrations.outputs.pending == 'true'
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v5
      - uses: actions/setup-node@v5
        with:
          node-version: "20"
          cache: "npm"
      - run: npm ci
      - run: npx prisma migrate deploy
        env:
          DATABASE_URL: ${{ secrets.DATABASE_URL }}
```

### Multi-Environment Deployment

```yaml
name: Deploy to Environment

on:
  push:
    branches:
      - main # Production
      - staging # Staging

jobs:
  migrate-and-deploy:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v5
      - uses: actions/setup-node@v5
        with:
          node-version: "20"
          cache: "npm"
      - run: npm ci

      - name: Set environment
        id: env
        run: |
          if [ "${{ github.ref }}" = "refs/heads/main" ]; then
            echo "DATABASE_URL=${{ secrets.PROD_DATABASE_URL }}" >> $GITHUB_ENV
            echo "env_name=production" >> $GITHUB_OUTPUT
          else
            echo "DATABASE_URL=${{ secrets.STAGING_DATABASE_URL }}" >> $GITHUB_ENV
            echo "env_name=staging" >> $GITHUB_OUTPUT
          fi

      - name: Apply migrations to ${{ steps.env.outputs.env_name }}
        run: npx prisma migrate deploy

      - name: Deploy application
        run: |
          # Environment-specific deployment
```

## Vercel

Vercel caches dependencies between builds, so the client can be stale. Add `prisma generate` to the `postinstall` script in `package.json`. For migrations:

### Option 1: Separate Migration Job (Recommended)

Run migrations in GitHub Actions before Vercel deployment:

```yaml
name: Deploy to Vercel

on:
  push:
    branches: [main]

jobs:
  migrate:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v5
      - uses: actions/setup-node@v5
        with:
          node-version: "20"
      - run: npm ci
      - run: npx prisma migrate deploy
        env:
          DATABASE_URL: ${{ secrets.DATABASE_URL }}

  deploy:
    needs: migrate
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v5
      - name: Deploy to Vercel
        run: npx --yes vercel deploy --prod
        env:
          VERCEL_TOKEN: ${{ secrets.VERCEL_TOKEN }}
          # From .vercel/project.json, which `vercel link` writes
          VERCEL_ORG_ID: ${{ secrets.VERCEL_ORG_ID }}
          VERCEL_PROJECT_ID: ${{ secrets.VERCEL_PROJECT_ID }}
```

### Option 2: Build-time Migrations

Prisma advises against this: use Option 1 for production. If you must,
add a script of its own to `package.json` and set it as the project's
Build Command in Vercel. Never put it in `build`, which also runs on
laptops and in CI:

```json
{
  "scripts": {
    "migrate-and-build": "prisma migrate deploy && prisma generate && next build"
  }
}
```

**Caution**: This runs migrations on every preview deployment, so an unmerged branch changes whatever database its preview uses. Give previews their own database first; without that, they share production's.

## Railway

Set the service's **Pre-Deploy Command** to:

```bash
npx prisma migrate deploy
```

Railway runs it in its own container before the new version starts, and
stops the deployment when it fails. A start command would run it again
in every replica.

For a one-off run from your own machine:

```bash
# Runs locally with the service's variables, so DATABASE_URL must be
# reachable from here (not a *.railway.internal address)
railway run npx prisma migrate deploy
```

## Docker Deployments

### Migration Container Pattern

Create a migration-only container that runs before the app:

```dockerfile
# Dockerfile.migrate
FROM node:20-alpine
WORKDIR /app
COPY package*.json ./
COPY prisma ./prisma/
# Prisma 7: COPY prisma.config.ts ./
RUN npm ci
CMD ["npx", "prisma", "migrate", "deploy"]
```

Docker Compose:

```yaml
services:
  db:
    image: postgres:15
    environment:
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}
    volumes:
      - db-data:/var/lib/postgresql/data # Survives `docker compose down`
    healthcheck:
      test: ["CMD", "pg_isready", "-U", "postgres"]
      interval: 5s
      retries: 10

  migrate:
    build:
      context: .
      dockerfile: Dockerfile.migrate
    environment:
      DATABASE_URL: ${DATABASE_URL}
    depends_on:
      db:
        condition: service_healthy

  app:
    build: .
    depends_on:
      migrate:
        condition: service_completed_successfully

volumes:
  db-data:
```

### Kubernetes Job

```yaml
apiVersion: batch/v1
kind: Job
metadata:
  name: prisma-migrate
spec:
  template:
    spec:
      containers:
        - name: migrate
          image: myapp:latest
          command: ["npx", "prisma", "migrate", "deploy"]
          env:
            - name: DATABASE_URL
              valueFrom:
                secretKeyRef:
                  name: db-credentials
                  key: url
      restartPolicy: Never
  backoffLimit: 3
```

## Migration Locking

When multiple instances might run migrations simultaneously:

### Advisory Locks (PostgreSQL)

Prisma Migrate takes a database advisory lock (PostgreSQL, MySQL, SQL
Server) around `migrate deploy`. The first instance acquires it; the
others wait, then find nothing pending.

### One Migrating Job

The lock prevents corruption, not wasted work or start-up stalls. Run
migrations from one place — a dedicated CI job, a release-phase command,
a Kubernetes Job — rather than from every replica's start command, and
let the application roll out only after that job succeeds. A hand-rolled
lock table is not a substitute: a crashed run leaves it held.

## Testing Migrations in CI

Before deploying to production, test migrations against a production-like database:

```yaml
jobs:
  test-migrations:
    runs-on: ubuntu-latest
    services:
      postgres:
        image: postgres:15
        env:
          POSTGRES_USER: test
          POSTGRES_PASSWORD: test
          POSTGRES_DB: test
        options: >-
          --health-cmd pg_isready
          --health-interval 10s
          --health-timeout 5s
          --health-retries 5
        ports:
          - 5432:5432

    steps:
      - uses: actions/checkout@v5
      - uses: actions/setup-node@v5
        with:
          node-version: "20"
      - run: npm ci

      - name: Test migrations
        run: |
          npx prisma migrate deploy
          npx prisma migrate reset --force  # Drop and reapply every migration from scratch
        env:
          DATABASE_URL: postgresql://test:test@localhost:5432/test
```

## Rollback Strategies

Prisma doesn't support automatic rollbacks. Plan for failures:

### 1. Pre-Deployment Backup

```yaml
- name: Backup database
  run: |
    # Without Prisma's own parameters (?schema=public), which pg_dump refuses
    pg_dump "$PG_DATABASE_URL" > backup_$(date +%Y%m%d_%H%M%S).sql
    # Then copy it to private storage: the runner's disk is erased with the job
  env:
    PG_DATABASE_URL: ${{ secrets.PG_DATABASE_URL }}
```

Restore into a new, empty database and point the application there. Over
the existing tables a plain dump fails part-way and changes nothing back:

```bash
psql -v ON_ERROR_STOP=1 "$NEW_DATABASE_URL" < backup_20240115_120000.sql
```

### 2. Manual Rollback Migration

Create a new migration that reverses the changes:

```bash
# After failed deployment
npx prisma migrate dev --create-only --name rollback_add_feature
# Edit the SQL to reverse the original migration
npx prisma migrate deploy
```

### 3. Resolve a Failed Migration

Only for a migration that failed part-way. Which command depends on what
you did by hand:

```bash
# You undid the part that ran: the next deploy runs it again
npx prisma migrate resolve --rolled-back 20240101_add_feature

# You finished the rest: no deploy runs it again
npx prisma migrate resolve --applied 20240101_add_feature
```

## Secrets Management

### GitHub Actions

Store in repository secrets:

- `PROD_DATABASE_URL` - Production database URL
- `STAGING_DATABASE_URL` - Staging database URL

The `a && b || c` expression below falls through to `c` whenever `b` is
empty, so a missing or misnamed production secret silently migrates
**staging** from main. Create both secrets under exactly these names.

### Environment-Specific URLs

```yaml
env:
  DATABASE_URL: ${{ github.ref == 'refs/heads/main' && secrets.PROD_DATABASE_URL || secrets.STAGING_DATABASE_URL }}
```

### Connection Pooling

Many deployment platforms require connection pooling. Use direct connection for migrations:

```yaml
- name: Migrate
  run: npx prisma migrate deploy
  env:
    # Direct connection for migrations
    DATABASE_URL: ${{ secrets.DATABASE_URL_DIRECT }}

- name: Deploy app
  env:
    # Pooled connection for app runtime
    DATABASE_URL: ${{ secrets.DATABASE_URL_POOLED }}
```

## Monitoring and Alerts

### Slack Notification on Failure

```yaml
- name: Notify on failure
  if: failure()
  uses: slackapi/slack-github-action@v4.1.0
  with:
    webhook: ${{ secrets.SLACK_WEBHOOK_URL }}
    webhook-type: incoming-webhook
    payload: |
      {
        "text": "Migration failed for ${{ github.repository }}",
        "blocks": [
          {
            "type": "section",
            "text": {
              "type": "mrkdwn",
              "text": "*Migration Failed* :x:\nRepo: ${{ github.repository }}\nBranch: ${{ github.ref }}\n<${{ github.server_url }}/${{ github.repository }}/actions/runs/${{ github.run_id }}|View Run>"
            }
          }
        ]
      }
```

## Summary Checklist

- [ ] Migrations run before application deployment
- [ ] Using `prisma migrate deploy` (not `migrate dev`)
- [ ] Database URL stored in CI/CD secrets
- [ ] Separate database URLs for each environment
- [ ] Backup strategy in place
- [ ] Migration status checks before deploy
- [ ] Failure notifications configured
- [ ] Connection pooling handled correctly
