// copy_fill (paged) and sinks (relocated): two pages and a part page are moved at start from
// where they were loaded to other RAM, and only the copy is ever used: its first 256 bytes go
// to the screen. The bytes at `image` are what the copy is used as
BasicUpstart2(start)
.label src = $fb
.label dst = $fd
.label home = $c000
start:  lda #<image
        sta src
        lda #>image
        sta src+1
        lda #<home
        sta dst
        lda #>home
        sta dst+1
        ldx #2
        ldy #0
page:   lda (src),y
        sta (dst),y
        iny
        bne page
        inc src+1
        inc dst+1
        dex
        bne page
part:   lda (src),y
        sta (dst),y
        iny
        cpy #$30
        bcc part
        ldx #0
show:   lda home,x
        sta $0400,x
        inx
        bne show
        rts
        .align $100
image:  .fill $230, <(i * 3 + 1)
after:  .byte 1, 2, 3
