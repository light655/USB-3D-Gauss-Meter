#include "main.h"
#include "stm32f103xb.h"
#include "stm32f1xx_hal.h"
#include "stm32f1xx_hal_gpio.h"
#include "stm32f1xx_hal_tim.h"
#include "usbd_cdc_if.h"
#include "TMAG5170.hpp"
#include "profiling.h"
#include "usbd_def.h"
#include <cstddef>
#include <cstdio>
#include <cstring>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif
    extern TIM_HandleTypeDef htim2;
#ifdef __cplusplus
}
#endif

union measure_frame {   // frame to hold 1 measurement data
    struct {
        uint32_t t1;
        int16_t Bx;
        int16_t By;
        int16_t Bz;
    } S;
    char arr[10];       // unioned with char array for easier iteration when sending data through USB
};

struct __attribute__((aligned(4))) usb_batch {  // struct to hold the data that will be sent through USB at once
    uint8_t pad[3];
    uint8_t count;
    measure_frame frames[USB_BATCH_SIZE];
};
static_assert(alignof(usb_batch) >= 4, "usb_batch must be 4-byte aligned");
static_assert(offsetof(usb_batch, count) == 3, "count must sit just before frames");
static_assert(offsetof(usb_batch, frames) == 4, "frames must be 4-byte aligned");

static struct usb_batch batches[2];    // two batches to prevent writing and reading at the same time

extern uint8_t usb_rx_buf[USB_BUF_LEN];
extern uint16_t usb_rx_buf_len;
extern uint8_t usb_rx_flag;

extern volatile uint8_t start_measurement_flag;

void app_main(void) {
    TMAG5170 myTMAG;

    myTMAG.init();
#ifndef PROFILING
    HAL_GPIO_WritePin(GPIOB, GPIO_PIN_1, GPIO_PIN_SET);
#endif

    while(1) {
        if(start_measurement_flag) {
            usb_rx_flag = 0;   // reset usb received flag

            uint8_t sr_byte = usb_rx_buf[1];
            uint8_t range_byte = usb_rx_buf[2];
            int32_t max_measurements = (usb_rx_buf[6] << 24) | (usb_rx_buf[5] << 16) | (usb_rx_buf[4] << 8) | usb_rx_buf[3];

            switch(sr_byte) {
            case 0:
                myTMAG.setConversionAverage(CONV_AVG_1x);
                break;
            case 1:
                myTMAG.setConversionAverage(CONV_AVG_2x);
                break;
            case 2:
                myTMAG.setConversionAverage(CONV_AVG_4x);
                break;
            case 3:
                myTMAG.setConversionAverage(CONV_AVG_8x);
                break;
            case 4:
                myTMAG.setConversionAverage(CONV_AVG_16x);
                break;
            default:
                myTMAG.setConversionAverage(CONV_AVG_32x);
            }

            // The odd ordering is to maintain compatibility with previous version
            switch(range_byte) {
            case 0:
                myTMAG.setMagneticRange(X_RANGE_75mT, Y_RANGE_75mT, Z_RANGE_75mT);
                break;
            case 1:
                myTMAG.setMagneticRange(X_RANGE_300mT, Y_RANGE_300mT, Z_RANGE_300mT);
                break;
            case 2:
                myTMAG.setMagneticRange(X_RANGE_150mT, Y_RANGE_150mT, Z_RANGE_150mT);
                break;
            default:
                myTMAG.setMagneticRange(X_RANGE_75mT, Y_RANGE_75mT, Z_RANGE_75mT);
            }

            CDC_Transmit_FS((uint8_t*)"D", 1);  // confirm setting

            myTMAG.enableMagneticChannel(true, true, true);
            myTMAG.setOperatingMode(OPERATING_MODE_ActiveMeasureMode);
            myTMAG.enableAlertOutput(true);

#ifndef PROFILING
            HAL_GPIO_WritePin(GPIOB, GPIO_PIN_0, GPIO_PIN_SET); // measuring indicator
#endif
            uint32_t t;
            int32_t timer_value, timer_value_prev;      // use int32_t to support subtractions that could go negative
            uint32_t tick_value, tick_value_prev;       // record ticks with HAL_GetTick() to detect lost samples if USB stalls
            HAL_TIM_IC_Start(&htim2, TIM_CHANNEL_4);    // start timer 2 in input capture mode
            TIM2->SR = ~(TIM_SR_CC4IF_Msk | TIM_SR_CC4OF_Msk);
                // clear the input capture interrupt and overcapture flags from the previous run

            int i = 0;
            int index;
            int which_batch = 0;
            struct usb_batch *writing_batch = &batches[which_batch];
            while(i < max_measurements && start_measurement_flag) {
                while(!(TIM2->SR & TIM_SR_CC4IF_Msk) && start_measurement_flag);
                    // wait for timer input capture flag, which is triggered by the falling edge of the alert pin
#ifdef PROFILING
                PROF0_HIGH();
#endif
                if(!start_measurement_flag) break;
                index = i % USB_BATCH_SIZE;
                union measure_frame *this_frame = &writing_batch->frames[index];

#ifdef PROFILING
                PROF1_HIGH();
#endif
                if (i == 0) {
                    t = 0;
                    timer_value_prev = TIM2->CCR4;      // read CCR4 (clears CC4IF automatically)
                    tick_value_prev = HAL_GetTick();
                } else {
                    timer_value = TIM2->CCR4;           // read CCR4 (clears CC4IF automatically)
                    tick_value = HAL_GetTick();

                    int timer_step = timer_value - timer_value_prev;
                    if (timer_step < 0) timer_step += 65536;
                        // + 65536 if the timer wraps

                    int tick_step_us = (tick_value - tick_value_prev) * 1000;
                    int cycles_lost = (tick_step_us - timer_step + 32768) / 65536;
                        // (tick_step_us - timer_step) calculates the rough time corresponding to the number of full timer wraps
                        // then, round the number of wraps to the nearest integer

                    t += timer_step + 65536 * cycles_lost;

                    timer_value_prev = timer_value;
                    tick_value_prev = tick_value;
                }
                this_frame->S.t1 = t;
#ifdef PROFILING
                PROF1_LOW();
#endif
                this_frame->S.Bx = myTMAG.readXRaw();
                this_frame->S.By = myTMAG.readYRaw();
                this_frame->S.Bz = myTMAG.readZRaw();

                if((i + 1) % USB_BATCH_SIZE == 0) {   // send batch of measurements through USB
                    writing_batch->count = USB_BATCH_SIZE;
                    uint16_t len = 1 + USB_BATCH_SIZE * sizeof(measure_frame);
                    while (CDC_Transmit_FS(&writing_batch->count, len) == USBD_BUSY);
                        // wait if the previous batch is still going out
                    which_batch ^= 1;   // switch to the other batch
                    writing_batch = &batches[which_batch];
                }

                i++;
#ifdef PROFILING
                PROF0_LOW();
#endif
            }

            if((i % USB_BATCH_SIZE) != 0) {     // deal with remaining unsent data
                writing_batch->count = i % USB_BATCH_SIZE;
                uint16_t len = (i % USB_BATCH_SIZE) * sizeof(measure_frame) + 1;
                while (CDC_Transmit_FS(&writing_batch->count, len) == USBD_BUSY);
                    // wait if the previous batch is still going out
            }

            myTMAG.enableMagneticChannel(false, false, false);
            myTMAG.setOperatingMode(OPERATING_MODE_ConfigurationMode);
            myTMAG.enableAlertOutput(false);

            HAL_TIM_IC_Stop(&htim2, TIM_CHANNEL_4);

#ifndef PROFILING
            HAL_GPIO_WritePin(GPIOB, GPIO_PIN_0, GPIO_PIN_RESET);   // turn off measuring indicator
#endif

            start_measurement_flag = 0;
        }
    }
}