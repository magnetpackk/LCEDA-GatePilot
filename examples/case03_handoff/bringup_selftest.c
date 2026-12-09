/*
 * Muse S31 Asuka ZeroCarrier - 出厂硬件上电自检骨架程序 (S7)
 * 绑定主板指纹: 2965ec6a1240a9194f4016d820ae4f70820d4e420fbccebf747976d6b78de325 (MCU: U1)
 * 模板类型: esp-idf
 * 使用方法: 与同目录 board_pins.h 一起放入工程源码编译烧录，打开串口监视器查看自检输出。
 */

#include "board_pins.h"
#include <stdio.h>

#include "driver/gpio.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

static void gatepilot_log_gpio_inventory(void) {
    printf("\n=== Muse S31 Asuka ZeroCarrier 硬件 Bring-Up 自检开始 ===\n");
    printf("[PIN] ZC_PIN_I2S_DOUT -> GPIO=%d (NET=I2S_DOUT)\n", (int)ZC_PIN_I2S_DOUT);
    printf("[PIN] ZC_PIN_LCD_RST -> GPIO=%d (NET=LCD_RST)\n", (int)ZC_PIN_LCD_RST);
    printf("[PIN] ZC_PIN_LCD_BL_PWM -> GPIO=%d (NET=LCD_BL_PWM)\n", (int)ZC_PIN_LCD_BL_PWM);
    printf("[PIN] ZC_PIN_LCD_CS -> GPIO=%d (NET=LCD_CS)\n", (int)ZC_PIN_LCD_CS);
    printf("[PIN] ZC_PIN_VBAT_ADC -> GPIO=%d (NET=VBAT_ADC)\n", (int)ZC_PIN_VBAT_ADC);
    printf("[PIN] ZC_PIN_LCD_MOSI -> GPIO=%d (NET=LCD_MOSI)\n", (int)ZC_PIN_LCD_MOSI);
    printf("[PIN] ZC_PIN_LCD_SCLK -> GPIO=%d (NET=LCD_SCLK)\n", (int)ZC_PIN_LCD_SCLK);
    printf("[PIN] ZC_PIN_LCD_DC -> GPIO=%d (NET=LCD_DC)\n", (int)ZC_PIN_LCD_DC);
    printf("[PIN] ZC_PIN_I2S_DIN -> GPIO=%d (NET=I2S_DIN)\n", (int)ZC_PIN_I2S_DIN);
    printf("[PIN] ZC_PIN_I2S_WS -> GPIO=%d (NET=I2S_WS)\n", (int)ZC_PIN_I2S_WS);
    printf("[PIN] ZC_PIN_KEY_AUX -> GPIO=%d (NET=KEY_AUX)\n", (int)ZC_PIN_KEY_AUX);
    printf("[PIN] ZC_PIN_KEY_PWR -> GPIO=%d (NET=KEY_PWR)\n", (int)ZC_PIN_KEY_PWR);
    printf("[PIN] ZC_PIN_KEY_TALK -> GPIO=%d (NET=KEY_TALK)\n", (int)ZC_PIN_KEY_TALK);
    printf("[PIN] ZC_PIN_I2S_BCLK -> GPIO=%d (NET=I2S_BCLK)\n", (int)ZC_PIN_I2S_BCLK);
    printf("[PIN] ZC_PIN_PA_SD -> GPIO=%d (NET=PA_SD)\n", (int)ZC_PIN_PA_SD);
}

static void gatepilot_test_inputs_and_adc(void) {
    /* 按键检测: KEY_AUX (外接 SW4(KEY_AUX)) */
    gpio_reset_pin(ZC_PIN_KEY_AUX);
    gpio_set_direction(ZC_PIN_KEY_AUX, GPIO_MODE_INPUT);
    gpio_set_pull_mode(ZC_PIN_KEY_AUX, GPIO_PULLUP_ONLY);
    printf("[KEY] ZC_PIN_KEY_AUX 当前电平=%d (请手按测试是否翻转)\n", gpio_get_level(ZC_PIN_KEY_AUX));
    /* 按键检测: KEY_PWR (外接 SW3(KEY_PWR)) */
    gpio_reset_pin(ZC_PIN_KEY_PWR);
    gpio_set_direction(ZC_PIN_KEY_PWR, GPIO_MODE_INPUT);
    gpio_set_pull_mode(ZC_PIN_KEY_PWR, GPIO_PULLUP_ONLY);
    printf("[KEY] ZC_PIN_KEY_PWR 当前电平=%d (请手按测试是否翻转)\n", gpio_get_level(ZC_PIN_KEY_PWR));
    /* 按键检测: KEY_TALK (外接 SW2(KEY_TALK)) */
    gpio_reset_pin(ZC_PIN_KEY_TALK);
    gpio_set_direction(ZC_PIN_KEY_TALK, GPIO_MODE_INPUT);
    gpio_set_pull_mode(ZC_PIN_KEY_TALK, GPIO_PULLUP_ONLY);
    printf("[KEY] ZC_PIN_KEY_TALK 当前电平=%d (请手按测试是否翻转)\n", gpio_get_level(ZC_PIN_KEY_TALK));
    /* ADC 分压采样子系统: R5(200kΩ) / R6(100kΩ) -> 倍率 3.0000x */
    const float ZC_PIN_VBAT_ADC_SCALE = 3.0000f;
    printf("[ADC] ZC_PIN_VBAT_ADC 实板分压还原系数=%.4f (源电源轨=VBAT_SW)\n", ZC_PIN_VBAT_ADC_SCALE);
    /* 待外设联调引脚: ZC_PIN_I2S_DOUT (I2S_DOUT) -> GPIO_NUM_58 */
    /* 待外设联调引脚: ZC_PIN_LCD_RST (LCD_RST) -> GPIO_NUM_59 */
    /* 待外设联调引脚: ZC_PIN_LCD_BL_PWM (LCD_BL_PWM) -> GPIO_NUM_51 */
    /* 待外设联调引脚: ZC_PIN_LCD_CS (LCD_CS) -> GPIO_NUM_50 */
    /* 待外设联调引脚: ZC_PIN_LCD_MOSI (LCD_MOSI) -> GPIO_NUM_48 */
    /* 待外设联调引脚: ZC_PIN_LCD_SCLK (LCD_SCLK) -> GPIO_NUM_47 */
    /* 待外设联调引脚: ZC_PIN_LCD_DC (LCD_DC) -> GPIO_NUM_46 */
    /* 待外设联调引脚: ZC_PIN_I2S_DIN (I2S_DIN) -> GPIO_NUM_6 */
}

void gatepilot_bringup_selftest_run(void) {
    gatepilot_log_gpio_inventory();
    gatepilot_test_inputs_and_adc();
    printf("=== Bring-Up 基础诊断完成，请逐项确认串口回显 ===\n");
}
