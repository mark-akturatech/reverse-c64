// a table of row addresses is summed up, 320 bytes a row: the 320 is a distance. One row on, the
// sum is $2140, and its low byte equals the low byte of the 320. The mask `#$40` is no half either.
BasicUpstart2(start)
.label ptr = $fb
.label row = $fd
start:  lda #<area
        sta row
base:   lda #>area
        sta row+1
        ldx #$00
next:   lda row
        sta rows_lo,x
        clc
steplo: adc #<320
        sta row
        lda row+1
        sta rows_hi,x
stephi: adc #>320
        sta row+1
        inx
        cpx #$05
        bne next
draw:   ldx #$01                 // (only this row is ever used)
        lda rows_lo,x
mask:   and #$40
        sta ptr
        lda rows_hi,x
        sta ptr+1
        ldy #$00
        tya
        sta (ptr),y
        jmp draw
rows_lo: .fill 5, 0
rows_hi: .fill 5, 0
* = $2000
area:   .fill 5*320, 0
