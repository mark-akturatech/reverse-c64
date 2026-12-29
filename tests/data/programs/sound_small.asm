// A program with a sound player of its own (sound-export tests): a four-note tune on voice 1
// and two effects on voice 2, started by the main loop when fire is pressed. The player is
// called once a pass of the main loop.
BasicUpstart2(start)
*= $0810
start:      sei
            lda #$00
            jsr snd_init
loop:       jsr snd_play
            lda $dc00
            and #$10
            bne loop
            ldx #$01
            jsr sfx_start
            jmp loop

snd_init:   sta cur_tune
            lda #$00
            sta pos
            sta sfx_on
            lda #$0f
            sta $d418
            rts

sfx_start:  lda sfx_lo,x
            sta $fb
            lda sfx_hi,x
            sta $fc
            lda #$00
            sta sfx_pos
            lda #$01
            sta sfx_on
            rts

snd_play:   ldy pos
            lda notes,y
            sta $d401
            lda #$11
            sta $d404
            iny
            cpy #$04
            bne !+
            ldy #$00
!:          sty pos
            lda sfx_on
            beq done
            ldy sfx_pos
            lda ($fb),y
            beq sfx_end
            sta $d408
            lda #$21
            sta $d40b
            inc sfx_pos
            rts
sfx_end:    lda #$00
            sta sfx_on
            sta $d40b
done:       rts

cur_tune:   .byte 0
pos:        .byte 0
sfx_on:     .byte 0
sfx_pos:    .byte 0
notes:      .byte 10, 20, 30, 40
sfx_lo:     .byte <sfx0, <sfx1
sfx_hi:     .byte >sfx0, >sfx1
sfx0:       .byte 5, 6, 7, 0
sfx1:       .byte 9, 8, 0
