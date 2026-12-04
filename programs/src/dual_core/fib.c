/*************************************************************************
 * filename: fib.c
 * author: carrollh@msoe.edu <Hunter Carroll>
 * date: 30 Nov 2026
 * provides:
 * - Recursive Fibonacci F(n) = F(n-1) + F(n-2), seeds F0 = 0, F1 = 1
 * - Shows each term on LEDR every 2 seconds
 * - Restarts at F0 when a term no longer fits in 10 LEDs (after F16 = 987)
 * - uses a subroutine for the delay
*************************************************************************/
#include <stdint.h>

#define LEDR (*(volatile uint32_t *)0xFF200000)
#define KEY (*(volatile uint32_t *)0xFF200050)

#define CLK_HZ 50000000    // 50 MHz
#define LOOPS_PER_MS 25000
#define LED_MASK 0X3FF

#define NOINLINE    __attribute__((noinline))

// function prototypes
static NOINLINE void delay(uint32_t time);
static NOINLINE __attribute__((optimize("no-optimize-sibling-calls"))) uint32_t fib(uint32_t n);

int main(void) {
    uint32_t n = 0;

    for(;;) {
        uint32_t value = fib(n);

        if (value > LED_MASK) {
            // if vlaue doesn't fit in 10 LEDS, restart at 0
            n = 0;
            value = 0;
        }

        LEDR = ~value & LED_MASK;  // active-low LEDs
        delay(2000);
        n++;
    }

    return 0;
}

/**
 * @brief Delays the function for milliseconds
 * 
 * @param time ms to delay
 */
static NOINLINE void delay(uint32_t time) {
    while (time > 0) {
        uint32_t loops = LOOPS_PER_MS;
        __asm__ volatile (
            "1: addi %0, %0, -1 \n"
            "   bnez %0, 1b     \n"
            : "+r"(loops));
        time--;
    }
}

/**
 * @brief Recursive fibonacci, F0 = 0, F1 = 1
 * 
 * @param n term to calculate
 * @return F(n)
 */
static NOINLINE __attribute__((optimize("no-optimize-sibling-calls"))) uint32_t fib(uint32_t n) {
    uint32_t result;

    if (n < 2) {
        result = n;
    } else {
        result = fib(n - 1) + fib(n - 2);
    }

    return result;
}