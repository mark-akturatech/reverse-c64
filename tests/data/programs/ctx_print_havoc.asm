// call arguments: the printer of ctx_print.asm, called after a store through a pointer read
// from the keyboard port (it may land anywhere, the word table included), so the table's
// bytes are unknown to the oracle; and from an NMI handler's program that hands back no
// register, so A at each call is unknown too
BasicUpstart2(start)
start:  sei
        lda #<nmi
        sta $fffa
        lda #>nmi
        sta $fffb
        lda $dc01
        sta $fd
        lda $dc00
        sta $fe
        ldy #0
        tya
        sta ($fd),y
        lda #2
        jsr print
        lda #3
        jsr print
        rts
nmi:    lda #0
        ldx #0
        ldy #0
        rti
print:  asl
        tay
        lda msgs,y
        sta $fb
        lda msgs+1,y
        sta $fc
        ldy #0
!:      lda ($fb),y
        beq done
        sta $0400,y
        iny
        bne !-
done:   rts
msgs:   .word m0, m1, m2, m3
        .encoding "screencode_upper"
m0:     .text "PRESS FIRE"
        .byte 0
m1:     .text "GAME OVER"
        .byte 0
m2:     .text "GET READY"
        .byte 0
m3:     .text "HIGH SCORE"
        .byte 0
