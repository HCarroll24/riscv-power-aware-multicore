/*************************************************************************
 * filename: count.c
 * author: carrollh@msoe.edu <Hunter Carroll>
 * date: 30 Nov 2026
 * provides:
 * - Grabs initial value from switches
 * - Counts up from the initial value every 1 second
 * - uses subroutines for the delay and to read the switches
*************************************************************************/
#include <stdint.h>

#define SWITCHES (*(volatile uint32_t *)0xFF200040)
#define HEX5_HEX4 (*(volatile uint32_t *)0xFF200030)
#define HEX3_HEX0 (*(volatile uint32_t *)0xFF200020)
#define KEY (*(volatile uint32_t *)0xFF200050)

#define SEG7_0      0b11000000  // active-low zero
#define SEG7_1      0b11111001  // active-low one
#define SEG7_2      0b10100100  // active-low two
#define SEG7_3      0b10110000  // active-low three
#define SEG7_4      0b10011001  // active-low four
#define SEG7_5      0b10010010  // active-low five
#define SEG7_6      0b10000010  // active-low six
#define SEG7_7      0b11111000  // active-low seven
#define SEG7_8      0b10000000  // active-low eight
#define SEG7_9      0b10010000  // active-low nine
#define SEG7_BLANK  0b11111111  // active-low blank

#define CLK_HZ      50000000    // 50 MHz
#define LOOPS_PER_MS    25000

#define MAX_COUNT 999999

#define NOINLINE    __attribute__((noinline))

// function prototypes
static NOINLINE void delay(uint32_t time);
static NOINLINE uint32_t read_switches(void);
static NOINLINE uint32_t digit_to_seg7(uint32_t digit);
static NOINLINE void display_number(uint32_t number);


int main(void) {
    // starting value read once from the switches
    uint32_t count = read_switches();

    for (;;) {
        display_number(count);
        delay(1000);
        count++;
        if (count > MAX_COUNT) {  // wrap around at 999999
            count = 0;
        }
    }
    
    return 0;   // should never reach this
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
 * @brief Grabs value from switches
 * 
 * @return value from switches, masked to 10 bits
 */
static NOINLINE uint32_t read_switches(void) {
    return SWITCHES & 0x3FF;    // 10 switches, mask to 10 bits
}

static NOINLINE uint32_t digit_to_seg7(uint32_t digit) {
    uint32_t pattern;

    if (digit == 0) {
        pattern = SEG7_0;
    } else if (digit == 1) {
        pattern = SEG7_1;
    } else if (digit == 2) {
        pattern = SEG7_2;
    } else if (digit == 3) {
        pattern = SEG7_3;
    } else if (digit == 4) {
        pattern = SEG7_4;
    } else if (digit == 5) {
        pattern = SEG7_5;
    } else if (digit == 6) {
        pattern = SEG7_6;
    } else if (digit == 7) {
        pattern = SEG7_7;
    } else if (digit == 8) {
        pattern = SEG7_8;
    } else if (digit == 9) {
        pattern = SEG7_9;
    } else {
        pattern = SEG7_BLANK; // blank for invalid digit
    }

    return pattern;
}

static NOINLINE void display_number(uint32_t number) {
    uint32_t low = 0;   //  HEX3..HEX0
    uint32_t high = 0;  //  HEX5..HEX4

    for (int i = 0; i < 6; i++) {
        uint32_t quotient = number / 10;
        uint32_t digit = number - (quotient * 10);
        uint32_t seg;
        if (number == 0 && i > 0) {
            seg = SEG7_BLANK; // blank leading zeros
        } else {
            seg = digit_to_seg7(digit);
        }

        if (i < 4) {
            low |= (seg << (i * 8));
        } else {
            high |= (seg << ((i - 4) * 8));
        }

        number = quotient;
    }

    HEX3_HEX0 = low;
    HEX5_HEX4 = high;
}