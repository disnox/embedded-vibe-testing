/* Example source only. The SPI and PWM options are disabled. */
void polling(void) {
    HAL_ADC1_Start();
    tick_read();
    can_publish();
}
