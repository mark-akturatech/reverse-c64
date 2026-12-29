// state: a bitmap cleared in 1000 steps of 8 bytes. The pointer's low byte steps by 8 and its
// high byte on the carry; the passes are counted by a 16-bit cell pair that counts down to
// zero (`LDA lo / BNE / DEC hi / DEC lo`, then `LDA lo / ORA hi / BNE`). Neither byte of the
// count is bounded on its own at the loop head, but the pair starts at 1000, so there are at
// most 1000 passes: the store reaches `$2000-$3F3F` and nothing else (not the port), and after
// the loop the pointer is exactly `$3F40`. The third loop counts up to zero from -512
// (`INC lo / BNE / INC hi`): 512 passes of 4 from `$4000` reach `$4000-$47FC`, then `$4800`. The second loop's count comes from a timer, so it
// may start at zero (65,536 passes): its store reaches every cell.
BasicUpstart2(start)
start:  lda #$00
        sta $fb
        lda #$20
        sta $fc
        lda #<1000
        sta $57
        lda #>1000
        sta $58
tile:   ldy #7
        lda #$00
store:  sta ($fb),y
        dey
        bpl store
        clc
        lda $fb
        adc #8
        sta $fb
        bcc same
        inc $fc
same:   lda $57
        bne low
        dec $58
low:    dec $57
        lda $57
        ora $58
        bne tile
        lda #$00
        sta $f7
        lda #$40
        sta $f8
        lda #<-512
        sta $57
        lda #>-512
        sta $58
up:     lda #$01
        ldy #0
third:  sta ($f7),y
        clc
        lda $f7
        adc #4
        sta $f7
        bcc same3
        inc $f8
same3:  inc $57
        bne high3
        inc $58
high3:  lda $58
        ora $57
        bne up
after:  lda $dc04
        sta $57
        lda $dc05
        sta $58
        lda #$00
        sta $fd
        lda #$20
        sta $fe
again:  ldy #0
        lda #$00
second: sta ($fd),y
        clc
        lda $fd
        adc #8
        sta $fd
        bcc next
        inc $fe
next:   lda $57
        bne low2
        dec $58
low2:   dec $57
        lda $57
        ora $58
        bne again
        rts
