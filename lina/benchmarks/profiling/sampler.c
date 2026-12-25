/* A small sampling profiler: records where the calling thread is executing.
 *
 * A high-resolution timer sends SIGPROF at irregular intervals, and the handler
 * stores the interrupted instruction pointer. The interval is random so that it
 * cannot fall into step with the measured loop. CPU time timers and
 * ITIMER_PROF are not used because they only fire on the kernel's tick.
 *
 * The clock is wall time. The process is pinned and never waits, so that is CPU
 * time, except when another process takes the CPU. Time spent in the kernel
 * (page faults, mmap) is counted at the user instruction that caused it.
 *
 * Loaded with ctypes, so nothing runs before start() or after stop().
 */
#define _GNU_SOURCE
#include <signal.h>
#include <stdint.h>
#include <string.h>
#include <sys/syscall.h>
#include <time.h>
#include <ucontext.h>
#include <unistd.h>

#define MAX_SAMPLES 200000

static uint64_t samples[MAX_SAMPLES];
static volatile int count;
static volatile int running;
static timer_t timer;
static long interval_ns;
static uint32_t random_state = 0x5EED;

static void arm(void)
{
	/* xorshift, then an interval between 0.5 and 1.5 times the mean */
	random_state ^= random_state << 13;
	random_state ^= random_state >> 17;
	random_state ^= random_state << 5;
	struct itimerspec next = {0};
	next.it_value.tv_nsec = interval_ns / 2 + random_state % interval_ns;
	timer_settime(timer, 0, &next, NULL); /* async-signal-safe */
}

static void on_signal(int signal, siginfo_t *info, void *context)
{
	(void)signal;
	(void)info;
	if (!running || count >= MAX_SAMPLES)
		return;
	samples[count] = ((ucontext_t *)context)->uc_mcontext.gregs[REG_RIP];
	count++;
	arm();
}

/* Returns 0 on success. mean_ns must be below one second. */
int start(long mean_ns)
{
	struct sigaction action;
	memset(&action, 0, sizeof action);
	action.sa_sigaction = on_signal;
	action.sa_flags = SA_SIGINFO | SA_RESTART;
	if (sigaction(SIGPROF, &action, NULL))
		return -1;

	struct sigevent event;
	memset(&event, 0, sizeof event);
	event.sigev_notify = SIGEV_THREAD_ID;
	event.sigev_signo = SIGPROF;
	event._sigev_un._tid = syscall(SYS_gettid);
	if (timer_create(CLOCK_MONOTONIC, &event, &timer))
		return -1;
	interval_ns = mean_ns;
	count = 0;
	running = 1;
	arm();
	return 0;
}

int stop(void)
{
	running = 0;
	timer_delete(timer);
	return count;
}

const uint64_t *data(void)
{
	return samples;
}

/* --- Control: two functions whose share of the time is known. ------------- */

static double now(void)
{
	struct timespec t;
	clock_gettime(CLOCK_MONOTONIC, &t);
	return t.tv_sec + t.tv_nsec * 1e-9;
}

__attribute__((noinline)) uint64_t control_a(long n)
{
	uint64_t x = 1;
	for (long i = 0; i < n; i++) {
		x = x * 6364136223846793005u + 1442695040888963407u;
		__asm__ volatile("" : "+r"(x));
	}
	return x;
}

/* Different instructions, so that the two are not the same kind of work. */
__attribute__((noinline)) uint64_t control_b(long n)
{
	uint64_t x = ~0ull;
	for (long i = 0; i < n; i++) {
		x = x / 3 + (x >> 7) + i;
		__asm__ volatile("" : "+r"(x));
	}
	return x;
}

/* Runs a(n_a), b(n_b) alternately for `seconds`. Returns the true share of a,
 * from clock readings around each call. Those cost about 20 ns, so calls should
 * take microseconds, and far less than PREEMPTED. A longer one means that another
 * process had the CPU for milliseconds. That is not time in a or b, and the
 * sampler does not see it either, so it must not count as the truth. */
#define PREEMPTED 500e-6
double control(long n_a, long n_b, double seconds)
{
	double in_a = 0, in_b = 0, begin = now(), t0 = begin;
	while (t0 - begin < seconds) {
		control_a(n_a);
		double t1 = now();
		control_b(n_b);
		double t2 = now();
		if (t1 - t0 < PREEMPTED && t2 - t1 < PREEMPTED) {
			in_a += t1 - t0;
			in_b += t2 - t1;
		}
		t0 = t2;
	}
	return in_a / (in_a + in_b);
}
