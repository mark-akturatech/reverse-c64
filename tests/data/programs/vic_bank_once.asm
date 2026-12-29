// vic_layout: the bank is set once, in a subroutine, before anything else. Every later $D018
// store is then shown in bank $4000 only: the bank the machine started with is no longer
// held when they run. The interrupt handler is installed after the bank is set, so its
// $D018 store is in bank $4000 too
BasicUpstart2(start)
start:  jsr setbank
        lda #$1c
        sta $d018
        sei
        lda #<irq
        sta $0314
        lda #>irq
        sta $0315
        cli
loop:   jmp loop
setbank:
        lda $dd00
        and #$fc
        ora #$02
        sta $dd00
        rts
irq:    lda #$1e
        sta $d018
        jmp $ea31
