/* Host C99/C23 simulation harness for `examples/fmx_motor_ctrl/motor_ctrl.fmx`.
 *
 * Exercises:
 *   1. Normal UART frame control & saturating PWM ramping;
 *   2. Saturating PWM clamping (`@sat_clamp` / `@sat_add` / `@sat_sub`);
 *   3. Bad XOR-CRC & bad sync-byte frame drop without disrupting active duty;
 *   4. 85 C hard overtemp cutoff -> `FaultOvertemp` (PWM=0);
 *   5. 75 C hysteresis latch (remains in `FaultOvertemp`, PWM=0);
 *   6. 70 C hysteresis recovery -> `Idle` -> `Running`;
 *   7. Bounded batch UART stream processing (`loop(max = 16)`);
 *   8. Custom freestanding `FMX_TRAP(code)` hook override via `setjmp`/`longjmp`.
 */

#include <setjmp.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>

static jmp_buf g_fmx_trap_env;
static int g_fmx_last_trap_code = 0;

#define FMX_TRAP(code)                                   \
    do {                                                 \
        g_fmx_last_trap_code = (int)(code);              \
        longjmp(g_fmx_trap_env, 1);                      \
    } while (0)

#include "motor_ctrl.c"

static void build_uart_frame(uint8_t out[4], uint16_t speed) {
    out[0] = 0xAAu;
    out[1] = (uint8_t)((speed >> 8) & 0xFFu);
    out[2] = (uint8_t)(speed & 0xFFu);
    out[3] = motor_uart_xor_crc(out[0], out[1], out[2]);
}

#define CHECK(cond, code)                                                     \
    do {                                                                      \
        if (!(cond)) {                                                        \
            fprintf(stderr, "host_sim FAIL [%d] at line %d: %s\n",            \
                    (code), __LINE__, #cond);                                 \
            return (code);                                                    \
        }                                                                     \
    } while (0)

int main(void) {
    MotorCtrl ctrl;
    uint8_t frame[4];
    uint8_t bad_frame[4];
    uint8_t stream[12];
    uint8_t status_reg;
    uint16_t pwm;
    uint16_t parsed = 0u;
    uint16_t processed;

    printf("sizeof(MotorCtrl)=%lu\n", (unsigned long)sizeof(MotorCtrl));
    printf("sizeof(MotorState)=%lu\n", (unsigned long)sizeof(MotorState));

    /* 1. Initialization & normal ramp control */
    motor_ctrl_init(&ctrl, 800u, 200u);
    CHECK(ctrl.state == MotorState_Idle, 1);
    CHECK(ctrl.pwm_duty == 0u, 2);
    CHECK(ctrl.temp_c == 25, 3);

    build_uart_frame(frame, 500u);
    pwm = motor_ctrl_step(&ctrl, frame, 4u, 40);
    CHECK(ctrl.state == MotorState_Running, 10);
    CHECK(ctrl.target_pwm == 500u, 11);
    CHECK(pwm == 200u && ctrl.pwm_duty == 200u, 12);
    CHECK(ctrl.rx_valid_frames == 1u && ctrl.rx_bad_frames == 0u, 13);

    pwm = motor_ctrl_step(&ctrl, frame, 4u, 42);
    CHECK(pwm == 400u, 14);
    pwm = motor_ctrl_step(&ctrl, frame, 4u, 44);
    CHECK(pwm == 500u, 15);

    status_reg = motor_ctrl_pack_status(ctrl);
    CHECK((status_reg & 0x03u) == 1u, 16);        /* state_bits = Running */
    CHECK(((status_reg >> 2) & 0x01u) == 0u, 17); /* fault_latched = 0 */
    CHECK(((status_reg >> 3) & 0x01u) == 1u, 18); /* pwm_active = 1 */
    CHECK(((status_reg >> 4) & 0x01u) == 0u, 19); /* temp_warn = 0 */

    /* 2. Saturating PWM clamping (command 5000 > max_pwm 800) */
    build_uart_frame(frame, 5000u);
    pwm = motor_ctrl_step(&ctrl, frame, 4u, 45);
    CHECK(ctrl.target_pwm == 800u, 20);
    CHECK(pwm == 700u, 21);
    pwm = motor_ctrl_step(&ctrl, frame, 4u, 45);
    CHECK(pwm == 800u && ctrl.pwm_duty == 800u, 22);
    CHECK(motor_clamp_pwm(65535u, 800u) == 800u, 23);
    CHECK(motor_ramp_pwm(950u, 1000u, 200u, 1000u) == 1000u, 24);

    /* 3. Bad CRC and bad sync-byte frames are dropped safely */
    build_uart_frame(bad_frame, 100u);
    bad_frame[3] ^= 0x01u; /* corrupt XOR CRC */
    pwm = motor_ctrl_step(&ctrl, bad_frame, 4u, 46);
    CHECK(ctrl.rx_bad_frames == 1u, 30);
    CHECK(ctrl.target_pwm == 800u && pwm == 800u, 31);

    build_uart_frame(bad_frame, 100u);
    bad_frame[0] = 0x55u; /* wrong sync byte */
    pwm = motor_ctrl_step(&ctrl, bad_frame, 4u, 46);
    CHECK(ctrl.rx_bad_frames == 2u, 32);
    CHECK(ctrl.target_pwm == 800u && pwm == 800u, 33);

    /* 4. 85 C hard overtemp cutoff */
    build_uart_frame(frame, 600u);
    pwm = motor_ctrl_step(&ctrl, frame, 4u, 85);
    CHECK(ctrl.state == MotorState_FaultOvertemp, 40);
    CHECK(pwm == 0u && ctrl.pwm_duty == 0u && ctrl.target_pwm == 0u, 41);
    CHECK(ctrl.fault_count == 1u, 42);

    status_reg = motor_ctrl_pack_status(ctrl);
    CHECK((status_reg & 0x03u) == 2u, 43);        /* state_bits = FaultOvertemp */
    CHECK(((status_reg >> 2) & 0x01u) == 1u, 44); /* fault_latched = 1 */
    CHECK(((status_reg >> 3) & 0x01u) == 0u, 45); /* pwm_active = 0 */
    CHECK(((status_reg >> 4) & 0x01u) == 1u, 46); /* temp_warn = 1 */

    /* 5. 75 C hysteresis latch: remains in FaultOvertemp, PWM stays 0 */
    build_uart_frame(frame, 400u);
    pwm = motor_ctrl_step(&ctrl, frame, 4u, 75);
    CHECK(ctrl.state == MotorState_FaultOvertemp, 50);
    CHECK(pwm == 0u && ctrl.pwm_duty == 0u && ctrl.target_pwm == 0u, 51);
    CHECK(ctrl.fault_count == 1u, 52);

    /* 6. 70 C hysteresis recovery -> Idle -> Running */
    build_uart_frame(frame, 300u);
    pwm = motor_ctrl_step(&ctrl, frame, 4u, 70);
    CHECK(ctrl.state == MotorState_Running, 60);
    CHECK(ctrl.target_pwm == 300u && pwm == 200u, 61);

    pwm = motor_ctrl_step(&ctrl, frame, 4u, 65);
    CHECK(ctrl.state == MotorState_Running, 62);
    CHECK(pwm == 300u, 63);

    /* 7. Bounded batch stream processing (3 frames -> ramp down to 0 -> Idle) */
    build_uart_frame(&stream[0], 0u);
    build_uart_frame(&stream[4], 0u);
    build_uart_frame(&stream[8], 0u);
    processed = motor_ctrl_process_batch(&ctrl, stream, 12u, 60);
    CHECK(processed == 3u, 70);
    CHECK(ctrl.pwm_duty == 0u && ctrl.target_pwm == 0u, 71);
    CHECK(ctrl.state == MotorState_Idle, 72);

    /* 8. Custom freestanding FMX_TRAP(code) hook verification */
    g_fmx_last_trap_code = 0;
    if (setjmp(g_fmx_trap_env) == 0) {
        (void)motor_clamp_pwm(500u, 1001u); /* violates where requires(max_pwm <= 1000) */
        CHECK(0, 80);
    }
    CHECK(g_fmx_last_trap_code == FMX_TRAP_CONTRACT && g_fmx_last_trap_code == 2, 81);

    g_fmx_last_trap_code = 0;
    if (setjmp(g_fmx_trap_env) == 0) {
        uint8_t short_buf[2] = {0xAAu, 0x00u};
        (void)motor_uart_parse_frame(short_buf, 2u, &parsed); /* violates frame.len >= 4 */
        CHECK(0, 82);
    }
    CHECK(g_fmx_last_trap_code == FMX_TRAP_CONTRACT && g_fmx_last_trap_code == 2, 83);

    printf("host_sim PASS: normal, clamp, bad-crc, 85C-cutoff, 75C-latch, 70C-recover, batch, FMX_TRAP\n");
    return 0;
}
