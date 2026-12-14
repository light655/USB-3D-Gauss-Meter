#ifndef PROFILING_H
#define PROFILING_H

#ifdef PROFILING
// this dummy ASM instruction prevents the compiler from moving instructions across this barrier
// note that PROF_WRITE only works on GPIOB
#define PROF_WRITE(v) do { \
        __asm volatile("" ::: "memory"); \
        GPIOB->BSRR = (v); \
        __asm volatile("" ::: "memory"); \
    } while (0)
#else
// PROF_WRITE does nothing outside of the profiling build
#define PROF_WRITE(v) do { } while (0)
#endif

#define PROF0_HIGH() PROF_WRITE(GPIO_BSRR_BS0)  // sets PB0 high
#define PROF0_LOW()  PROF_WRITE(GPIO_BSRR_BR0)  // sets PB0 low
#define PROF1_HIGH() PROF_WRITE(GPIO_BSRR_BS1)  // sets PB1 high
#define PROF1_LOW()  PROF_WRITE(GPIO_BSRR_BR1)  // sets PB1 low

#endif