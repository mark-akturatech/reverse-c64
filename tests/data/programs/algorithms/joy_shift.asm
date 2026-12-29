// KB snippet joystick/joystick-direction-and-fire-test-by-shifting-dc00, converted to
// KickAssembler (label colons). Harness: an interrupt that counts `sync` (the wait at the top
// needs one), the routines it calls and its cells.
BasicUpstart2(start)
start:      sei
            lda #<irq
            sta $0314
            lda #>irq
            sta $0315
            cli
titloop:    lda #$00
            sta sync
            cmp sync
            beq *-3
            jsr scrolltext
            jsr coleffect
            jsr makewinscore
            lda $dc00
            lsr
            bcs tdown1
            jsr addround
            jmp titloop
tdown1:     lsr
            bcs tleft1
            jsr subround
            jmp titloop
tleft1:     lsr
            bcs tright1
            jsr setslow
            jmp titloop
tright1:    lsr
            bcs tfire1
            jsr setfast
            jmp titloop
tfire1:     lsr
            bcs tp1
            jmp game
tp1:        lda $dc01
            lsr
            bcs tdown2
            jsr addround
            jmp titloop
tdown2:     lsr
            bcs tleft2
            jsr subround
            jmp titloop
tleft2:     lsr
            bcs tright2
            jsr setslow
            jmp titloop
tright2:    lsr
            bcs tfire2
            jsr setfast
            jmp titloop
tfire2:     lsr
            bcs nojoyt
            jmp game
nojoyt:     jmp titloop
scrolltext: rts
coleffect:  rts
makewinscore: rts
addround:   inc round
            rts
subround:   dec round
            rts
setslow:    lda #1
            sta speed
            rts
setfast:    lda #4
            sta speed
            rts
irq:        inc sync
            jmp $ea31
game:       inc $d020
            jmp game
sync:       .byte 0
round:      .byte 0
speed:      .byte 0
