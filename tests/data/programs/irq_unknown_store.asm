// state: the handler tests `flag`, which only its own store through an unknown pointer can
// set (the pointer comes from a timer). The store's address cannot be listed, so `flag` is no
// cell of `irq_cells`; it is still interrupt-written: every cell the store can reach is unknown
// at the handler's next entry and wherever the main line can be interrupted.
BasicUpstart2(start)
start:  sei
        lda #<irq
        sta $0314
        lda #>irq
        sta $0315
        cli
loop:   lda flag
        beq loop
got:    inc $d021
        jmp loop
irq:    lda flag
        beq count
seen:   inc $d020
        jmp out
count:  inc ticks
        lda $dc04
        sta $fb
        lda $dc05
        sta $fc
        ldy #$00
        lda #$01
        sta ($fb),y
out:    jmp $ea31
flag:   .byte 0
ticks:  .byte 0
