// KB snippet joystick/joystick-read-through-offset-lookup-tables, as written (KickAssembler;
// `CIA1.DataPortB` is `$DC01`). Harness: a call that adds the two moves to a position.
BasicUpstart2(start)
start:      jsr Joystick
            sta movex
            sty movey
            jmp start
Joystick:
    ldx $dc01
    cpx #%11110000      // Carry Clear = Fire, Set = No Fire.
    ldy ytab - $e5,x
    lda xtab - $e5,x
    rts
ytab:
    .byte $01, $ff, $00, $00, $01, $ff, $00, $00, $01, $ff, $00, $00, $00, $00, $00, $00
    .byte $01, $ff, $00, $00, $01, $ff, $00, $00, $01, $ff, $00
xtab:
    .byte $01, $01, $01, $00, $ff, $ff, $ff, $00, $00, $00, $00, $00, $00, $00, $00, $00
    .byte $01, $01, $01, $00, $ff, $ff, $ff, $00, $00, $00, $00
movex:      .byte 0
movey:      .byte 0
