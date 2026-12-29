// split_sprites: two sinks over one start. Sprite 0 shows the shape at $3000 (pointer $C0), and
// a loop copies the 256 bytes from $3000 into the shape sprite 1 shows at $2000: the VIC says
// $3000-$303F is one 64-byte frame, the copy says $3000-$30FF moves as one 256-byte block. One
// sprite set over $3000-$30FF in frames of 64 (the copy moves four of them), never two
BasicUpstart2(start)
start:  lda #$c0
        sta $07f8
        lda #$80
        sta $07f9
        lda #3
        sta $d015
        ldx #0
c1:     lda shapes,x
        sta dest,x
        inx
        bne c1
        rts
        .fill $2000 - *, 0
dest:   .fill 256, 0
        .fill $3000 - *, 0
shapes: .fill 256, (i * 11) & $ff | 1
