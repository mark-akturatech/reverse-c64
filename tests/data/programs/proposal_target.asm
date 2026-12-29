// proposals: a JMP (vec) whose low byte comes from the joystick port, so no pass can name the
// target; `handler` is reached only through it
BasicUpstart2(start)
start:  lda $dc01
wlo:    sta vec
        lda #>handler
whi:    sta vec+1
go:     jmp (vec)
        .align $100
handler:
        inc $d020
        rts
other:  dec $d020
        rts
vec:    .word 0
