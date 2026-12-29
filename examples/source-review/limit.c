/* A scheduler may call set_limit before or after a sampling cycle. */
static int limit;

void set_limit(int next)
{
    limit = next;
}

int evaluate(int sample, int enabled)
{
    if (sample >= limit && enabled) {
        return 1;
    }
    return 0;
}
