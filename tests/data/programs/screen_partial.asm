// split_screen: a 10 x 5 window drawn row by row. The source rows are 10 bytes apart, the
// screen rows 40
BasicUpstart2(start)
.label p = $fb
.label q = $fd
start:  ldx #4
row:    lda src_lo,x
        sta p
        lda src_hi,x
        sta p+1
        lda dst_lo,x
        sta q
        lda dst_hi,x
        sta q+1
        ldy #9
!:      lda (p),y
        sta (q),y
        dey
        bpl !-
        dex
        bpl row
        rts
src_lo: .fill 5, <(window + i * 10)
src_hi: .fill 5, >(window + i * 10)
dst_lo: .fill 5, <($0400 + 5 * 40 + 15 + i * 40)
dst_hi: .fill 5, >($0400 + 5 * 40 + 15 + i * 40)
window: .fill 50, $40 + mod(i * 7, 23)
