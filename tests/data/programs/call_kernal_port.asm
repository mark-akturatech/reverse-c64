// call_kernal_port (a snapshot under $01 = $37, other RAM zeros): `guess` runs under a port it
// reads from the keyboard, so its `JSR $FFBD` may reach RAM there (a BRK) or SETNAM.
// `named` calls $FFBD under $37: SETNAM, which returns; the RAM decoded at $FFBD from `guess` is
// not its callee. `ram` holds a routine at $FFE4 that returns and writes $C0 (walked from
// `guess` too); `kept` calls GETIN under $37, which leaves $C0 alone. `plain` calls CHROUT under
// the unknown port too: the RAM below it is zeros nothing writes, so it is the KERNAL.
* = $0810
start:  jsr named
        jsr kept
        jsr guess
loop:   jmp loop
named:  lda #0
        jsr $ffbd
done:   inc $d020
        rts
kept:   lda #1
        sta $c0
        jsr $ffe4
back:   lda $c0
        sta $d020
        rts
guess:  lda $dc01
        sta $01
        jsr $ffe4
        jsr $ffbd
maybe:  inc $d021
plain:  jsr $ffd2
put:    rts
* = $ffbd
        .byte 0, 1, 2           // (BRK, which never returns)
* = $ffe4
ram:    lda #$63
        sta $c0
        rts
