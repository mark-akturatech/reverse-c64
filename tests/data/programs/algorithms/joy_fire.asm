// KB snippet joystick/test-the-joystick-2-fire-button, converted to KickAssembler (near miss
// for joystick_decode: one bit tested). Harness: a loop and the pressed branch.
BasicUpstart2(start)
start:
lda $dc00      // read gameport2
and #$10       // isolate button bit
beq is_pressed // if =0 then button is down, not vice versa!
jmp start
is_pressed:
        inc $d020
        jmp start
