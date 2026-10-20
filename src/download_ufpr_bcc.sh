URL_BASE="https://www.inf.ufpr.br/bcc/tcc"
INPUT_FILE="../resources/lista_tccs.txt"

while read name
do 
	wget -P tccs/bcc/ "$URL_BASE/$name"; 
done < $INPUT_FILE
