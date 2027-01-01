// two cells that are a pointer in one routine and two small numbers in another: `lda #15 / sta
// ptr / lda #3 / sta ptr+1` names no place in the system's memory.
BasicUpstart2(start)
.label ptr = $fb
start:  jsr fill
        jsr count
        jmp start
fill:   lda #<area
        sta ptr
        lda #>area
        sta ptr+1
        ldy #$00
        tya
        sta (ptr),y
        rts
count:
few:    lda #15
        sta ptr
more:   lda #3
        sta ptr+1
!:      dec ptr
        bne !-
        dec ptr+1
        bne !-
        rts
area:   .fill 4, 0
