// The unpacked program of the packed test programs, 2 KB at $2000, as bytes (a packed file
// cannot assemble it and read it back): it copies a table to the screen and flashes the border.
//   $2000 ldx #0 / $2002 lda $2010,x / $2005 sta $0400,x / $2008 inx / $2009 bne $2002
//   $200B inc $d020 / $200E jmp $200b / $2011 the table
.var body = List().add($a2, $00, $bd, $10, $20, $9d, $00, $04, $e8, $d0, $f7,
                       $ee, $20, $d0, $4c, $0b, $20)
.for (var i = body.size(); i < 2048; i++) .eval body.add((i * 37 + (i >> 3)) & $ff)

// The packed payload: each byte XOR the next value of an 8-bit Galois LFSR (x^8+x^4+x^3+x^2+1,
// seed $5a), which the decruncher steps before every byte.
.macro Payload() {
    .var k = $5a
    .for (var i = 0; i < 2048; i++) {
        .eval k = k << 1
        .if (k > 255) .eval k = k ^ $11d
        .byte body.get(i) ^ k
    }
}
