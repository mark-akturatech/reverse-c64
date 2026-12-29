// resolve, snapshot: the NMI handler selects a charset at $0000 while the VIC bank is still the
// starting one, a layout that holds only if the interrupt comes before the main line moves the
// bank (a weak, inferred sink over $0000-$03FF). The main line uses a pointer at $FB/$FC, a
// counter at $02 and a colour at $0340 by their addresses: each is a variable of its own, not
// a byte of that charset
* = $0318
        .word nmi
* = $4000
start:  ldx #0
wait:   dex
        bne wait
        lda $dd00
        and #$fc
        ora #$02
        sta $dd00
main:   lda #$1c
        sta $d018
        lda #$00
        sta $fb
        lda #$50
        sta $fc
loop:   ldy #0
        lda $02
        sta ($fb),y
        inc $02
        lda $0340
        sta $d020
        jmp loop
nmi:    pha
        lda #$10
        sta $d018
        pla
        rti
